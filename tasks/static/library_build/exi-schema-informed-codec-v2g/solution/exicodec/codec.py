"""EXI body encoding and decoding (EXI 1.0 sections 6, 8 and 9)."""

import zlib

from .bits import EXIError, Reader, Writer, width
from .grammar import (
    XSI_NIL,
    XSI_TYPE,
    BuiltinElement,
    Options,
    Prod,
    SchemaGrammars,
    builtin_document,
    builtin_fragment,
)
from .strtab import XSI_NS, StringTable, read_string, write_string
from .types import STRING, RepFactory, ValueCoder, dtr_target, parse_boolean


class EncodeError(Exception):
    """An input event that strict grammars cannot represent."""

    def __init__(self, kind, index, rep=None):
        super().__init__(f"{kind} error at event {index}")
        self.kind = kind
        self.index = index
        self.rep = rep


_GRAMMARS = {}


class Config:
    """Everything that fixes how a body is coded: options, schemas, and the grammars. Schema-informed
    grammars never change while a stream is coded, so they are shared within one process."""

    def __init__(self, options, schemas):
        self.o = options
        self.schemas = schemas
        pres = options.get("preserve", {}) or {}
        self.strict = bool(options.get("strict"))
        self.fragment = bool(options.get("fragment"))
        self.comments = bool(pres.get("comments"))
        self.pis = bool(pres.get("pis"))
        self.prefixes = bool(pres.get("prefixes"))
        self.lexical = bool(pres.get("lexicalValues"))
        self.compression = bool(options.get("compression"))
        self.alignment = options.get("alignment", "bit-packed")
        self.aligned = self.compression or self.alignment in (
            "byte-alignment",
            "pre-compression",
        )
        self.channels = self.compression or self.alignment == "pre-compression"
        self.block_size = options.get("blockSize") or 1000000
        self.max_length = options.get("valueMaxLength")
        self.capacity = options.get("valuePartitionCapacity")
        dtr = {}
        if schemas is not None and not self.lexical:
            for m in options.get("datatypeRepresentationMap") or []:
                t = tuple(m["type"])
                r = tuple(m["representation"])
                dtr_target(r)
                dtr[t] = r
        self.gopts = Options(
            self.strict, self.comments, self.pis, self.prefixes, self.lexical
        )
        if schemas is not None:
            key = (
                id(schemas),
                self.strict,
                self.comments,
                self.pis,
                self.prefixes,
                self.lexical,
                tuple(sorted(dtr.items())),
            )
            cached = _GRAMMARS.get(key)
            if cached is None or cached[0] is not schemas:
                cached = (schemas, RepFactory(schemas, self.lexical, dtr))
                cached = cached + (SchemaGrammars(schemas, cached[1], self.gopts),)
                _GRAMMARS[key] = cached
            self.reps = cached[1]
            self.grammars = cached[2]
        else:
            self.reps = None
            self.grammars = None

    def new_table(self):
        if self.schemas is None:
            return StringTable(max_length=self.max_length, capacity=self.capacity)
        s = self.schemas
        uris = set(s.target_namespaces) | set(s.wildcard_uris)
        locs = {}
        for e in s.all_elements:
            locs.setdefault(e.ns, set()).add(e.name)
        for a in s.all_attributes:
            locs.setdefault(a.ns, set()).add(a.name)
        for t in s.named_types:
            locs.setdefault(t.ns, set()).add(t.name)
        for u in locs:
            uris.add(u)
        return StringTable(uris, locs, True, self.max_length, self.capacity)


class Frame:
    __slots__ = ("builtin", "info", "qname", "state")

    def __init__(self, state, qname, info, builtin):
        self.state = state
        self.qname = qname
        self.info = info
        self.builtin = builtin


class Session:
    """Grammar navigation shared by the encoder and the decoder."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.table = cfg.new_table()
        self.values = ValueCoder(self.table)
        self.builtin_grammars = {}
        if cfg.grammars is not None:
            self.doc = (
                cfg.grammars.fragment() if cfg.fragment else cfg.grammars.document()
            )
        else:
            self.doc = (
                builtin_fragment(cfg.gopts)
                if cfg.fragment
                else builtin_document(cfg.gopts)
            )
        self.learning_fragment = cfg.grammars is None and cfg.fragment

    def global_attribute(self, q):
        s = self.cfg.schemas
        if s is None:
            return None
        a = s.attributes.get(q)
        if a is None or not hasattr(a, "type"):
            return None
        return self.cfg.reps.rep(a.type)

    def element_entry(self, prod, qname):
        """The entry state and frame info for an element matched by prod."""
        g = self.cfg.grammars
        decl = prod.decl if prod.kind == "SE" else None
        if isinstance(decl, tuple):
            return g.element_fragment(), {"relaxed": True}, False
        if decl is not None:
            st = g.element_grammar(decl)
            return st, st.grammar, False
        if g is not None:
            e = g.schemas.elements.get(qname)
            if e is not None and not isinstance(e, dict) and hasattr(e, "type"):
                st = g.element_grammar(e)
                return st, st.grammar, False
        b = self.builtin_grammars.get(qname)
        if b is None:
            b = BuiltinElement(qname, self.cfg.gopts)
            self.builtin_grammars[qname] = b
        return b.start, None, True

    def type_switch(self, frame, tq):
        g = self.cfg.grammars
        if g is None:
            return
        s = g.schemas
        t = s.simple.get(tq)
        if t is None:
            t = s.complex.get(tq)
        if t is None or not hasattr(t, "is_simple"):
            return
        st = g.type_grammar(t)
        frame.state = st
        frame.info = st.grammar
        frame.builtin = False

    def nil_switch(self, frame):
        g = self.cfg.grammars
        info = frame.info
        if frame.builtin or info is None:
            return
        if info.get("relaxed"):
            g.element_fragment()
            frame.state = g._ef_empty
            frame.info = {"relaxed": True, "empty": True}
            return
        if info.get("empty"):
            return
        st = g.type_grammar(info["type"], empty=True)
        frame.state = st
        frame.info = st.grammar


# ---------------------------------------------------------------------------------------------
# Channels


class Channels:
    """Value channels of the current block (9.2)."""

    def __init__(self):
        self.order = []
        self.items = {}
        self.count = 0

    def add(self, key, item):
        if key not in self.items:
            self.items[key] = []
            self.order.append(key)
        self.items[key].append(item)
        self.count += 1


def _deflate(data):
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


# ---------------------------------------------------------------------------------------------
# Encoder


class Encoder:
    def __init__(self, cfg, events):
        self.cfg = cfg
        self.events = events
        self.s = Session(cfg)
        self.w = Writer(cfg.aligned)
        self.bounds = []
        self.segments = []
        self.ns_scope = []

    # -- output -------------------------------------------------------------------------------
    def code(self, state, prod):
        for v, n in state.code_of(prod):
            self.w.nbit(v, n)

    def value(self, key, rep, parsed, typed, raw):
        if self.cfg.channels:
            self.chan.add(key, (rep, parsed, typed, raw))
            return
        if typed:
            self.s.values.write(self.w, rep, parsed, key)
        else:
            self.s.values.write_untyped(self.w, raw, key)

    def qname_parts(
        self, uri, local, prefix, with_uri=True, with_local=True, is_se=False
    ):
        t = self.s.table
        if with_uri:
            ui = t.write_uri(self.w, uri)
        else:
            ui = t.add_uri(uri)
        if with_local:
            t.write_local(self.w, ui, local)
        if self.cfg.prefixes:
            t.write_qname_prefix(self.w, ui, prefix if prefix is not None else "")

    # -- driving ------------------------------------------------------------------------------
    def run(self):
        cfg = self.cfg
        self.stack = []
        self.cur = None
        self.chan = Channels()
        self.block_start = 0
        idx = 0
        for idx, ev in enumerate(self.events):
            self.index = idx
            self.event(ev)
            if not cfg.channels:
                self.bounds.append(self.w.bitpos())
            elif self.chan.count >= cfg.block_size:
                self.flush_block()
        if cfg.channels:
            if self.chan.count or self.w.buf or self.w.nacc:
                self.flush_block()
            return b"".join(seg for seg in self.blocks_out)
        return self.w.getvalue()

    blocks_out = None

    def flush_block(self):
        if self.blocks_out is None:
            self.blocks_out = []
        cfg = self.cfg
        structure = self.w.getvalue()
        self.w = Writer(True)
        chans = []
        for key in self.chan.order:
            cw = Writer(True)
            for rep, parsed, typed, raw in self.chan.items[key]:
                if typed:
                    self.s.values.write(cw, rep, parsed, key)
                else:
                    self.s.values.write_untyped(cw, raw, key)
            chans.append((key, len(self.chan.items[key]), cw.getvalue()))
        streams = []
        if self.chan.count <= 100:
            streams.append(
                [("structure", structure)] + [("value", c[2]) for c in chans]
            )
        else:
            streams.append([("structure", structure)])
            small = [("value", c[2]) for c in chans if c[1] <= 100]
            if small:
                streams.append(small)
            for c in chans:
                if c[1] > 100:
                    streams.append([("value", c[2])])
        for st in streams:
            data = b"".join(x[1] for x in st)
            if not data:
                continue
            if cfg.compression:
                self.blocks_out.append(_deflate(data))
                self.segments.append(("stream", data))
            else:
                for _kind, d in st:
                    if d:
                        self.segments.append(("channel", d))
                self.blocks_out.append(data)
        self.chan = Channels()

    def fail(self, kind, rep=None):
        raise EncodeError(kind, self.index, rep)

    def event(self, ev):
        k = ev[0]
        if k == "SD":
            self.cur = Frame(self.s.doc, None, None, self.s.learning_fragment)
            return
        if k == "ED":
            st = self.cur.state
            p = st.find(("ED",))
            if p is None:
                self.fail("structure")
            self.code(st, p)
            return
        if k == "SE":
            self.start_element(ev[1], ev[2], ev[3] if len(ev) > 3 else None)
        elif k == "EE":
            self.end_element()
        elif k == "AT":
            self.attribute(ev)
        elif k == "NS":
            self.namespace(ev[1], ev[2], ev[3])
        elif k == "CH":
            self.characters(ev[1])
        elif k == "CM":
            st = self.cur.state
            p = st.find(("CM",))
            if p is None:
                self.fail("structure")
            self.code(st, p)
            write_string(self.w, ev[1])
            self.cur.state = p.nxt
        elif k == "PI":
            st = self.cur.state
            p = st.find(("PI",))
            if p is None:
                self.fail("structure")
            self.code(st, p)
            write_string(self.w, ev[1])
            write_string(self.w, ev[2])
            self.cur.state = p.nxt
        else:
            raise EXIError("unknown event " + k)

    def start_element(self, uri, local, prefix):
        q = (uri, local)
        frame = self.cur
        st = frame.state
        p = st.find(("SE",), lambda x: x.qname == q, levels=(1,))
        how = "qname"
        if p is None:
            p = st.find(("SE_URI",), lambda x: x.uri == uri, levels=(1,))
            how = "uri"
        if p is None:
            p = st.find(("SE_ANY",), levels=(1, 2))
            how = "any"
        if p is None:
            self.fail("structure")
        self.code(st, p)
        self.qname_parts(
            uri,
            local,
            prefix,
            with_uri=(how == "any"),
            with_local=(how != "qname"),
            is_se=True,
        )
        if frame.builtin and how == "any" and p in st.l2:
            frame.state.grammar.learn(st, p, q)
        elif (
            self.s.learning_fragment
            and frame is self.cur
            and st is self.s.doc
            and how == "any"
        ):
            st.l1.insert(0, Prod("SE", p.nxt, qname=q))
        frame.state = p.nxt
        entry, info, builtin = self.s.element_entry(p, q)
        self.stack.append(frame)
        self.cur = Frame(entry, q, info, builtin)

    def end_element(self):
        frame = self.cur
        st = frame.state
        p = st.find(("EE",))
        if p is None:
            if self.cfg.strict:
                ch = st.find(("CH",), levels=(1,))
                if (
                    ch is not None
                    and ch.rep is not None
                    and self.s.values.parse(ch.rep, "") is not None
                ):
                    self.characters("")
                    st = frame.state
                    p = st.find(("EE",))
            if p is None:
                self.fail("structure")
        self.code(st, p)
        if frame.builtin and p in st.l2:
            st.grammar.learn(st, p)
        self.cur = self.stack.pop()

    def namespace(self, uri, prefix, local_ns):
        st = self.cur.state
        p = st.find(("NS",))
        if p is None:
            self.fail("structure")
        self.code(st, p)
        t = self.s.table
        ui = t.write_uri(self.w, uri)
        t.write_prefix_compact(self.w, ui, prefix)
        self.w.boolean(local_ns)
        self.cur.state = p.nxt

    def attribute(self, ev):
        uri, local, prefix, raw = ev[1], ev[2], ev[3], ev[4]
        q = (uri, local)
        frame = self.cur
        st = frame.state
        if q == XSI_TYPE and not frame.builtin:
            self.xsi_type(ev, st, frame)
            return
        if q == XSI_NIL and not frame.builtin:
            p = st.find(("XSI_NIL",))
            if p is not None:
                b = parse_boolean(raw)
                if b is not None:
                    self.code(st, p)
                    self.qname_prefix_only(uri, prefix)
                    self.w.boolean(b in ("true", "1"))
                    frame.state = p.nxt
                    if b in ("true", "1"):
                        self.s.nil_switch(frame)
                    return
                if self.cfg.strict:
                    self.fail("value", "nil")
                u = st.find(("AT_ANY_UNTYPED",), levels=(3,))
                self.code(st, u)
                self.qname_parts(uri, local, prefix)
                self.value(q, STRING, None, False, raw)
                frame.state = u.nxt
                return
            # xsi:nil is never represented by an AT(*) production of a schema-informed grammar
            if self.cfg.strict:
                self.fail("structure")
            raise EXIError("xsi:nil where no AT(xsi:nil) production exists")
        if frame.builtin:
            self.builtin_attribute(ev, st, frame)
            return
        # declared attribute
        p = st.find(("AT",), lambda x: x.qname == q, levels=(1,))
        if p is not None:
            parsed = self.s.values.parse(p.rep, raw)
            if parsed is not None:
                self.code(st, p)
                if self.cfg.prefixes:
                    self.qname_prefix_only(uri, prefix)
                self.value(q, p.rep, parsed, True, raw)
                frame.state = p.nxt
                return
            if self.cfg.strict:
                self.fail("value", p.rep)
            u = st.find(("AT_UNTYPED",), lambda x: x.qname == q, levels=(3,))
            self.code(st, u)
            if self.cfg.prefixes:
                self.qname_prefix_only(uri, prefix)
            self.value(q, STRING, None, False, raw)
            frame.state = u.nxt
            return
        p = st.find(("AT_URI",), lambda x: x.uri == uri, levels=(1,))
        how = "uri"
        if p is None:
            p = st.find(("AT_ANY",), levels=(1, 2))
            how = "any"
        if p is None:
            if self.cfg.strict:
                self.fail("structure")
            raise EXIError("no attribute production")
        grep = self.s.global_attribute(q)
        if grep is not None:
            parsed = self.s.values.parse(grep, raw)
            if parsed is None:
                u = st.find(("AT_ANY_UNTYPED",), levels=(3,))
                if u is None:
                    self.fail("value", grep)
                self.code(st, u)
                self.qname_parts(uri, local, prefix)
                self.value(q, STRING, None, False, raw)
                frame.state = u.nxt
                return
            self.code(st, p)
            self.qname_parts(uri, local, prefix, with_uri=(how == "any"))
            self.value(q, grep, parsed, True, raw)
            frame.state = p.nxt
            return
        self.code(st, p)
        self.qname_parts(uri, local, prefix, with_uri=(how == "any"))
        self.value(q, STRING, None, False, raw)
        frame.state = p.nxt

    def qname_prefix_only(self, uri, prefix):
        if self.cfg.prefixes:
            t = self.s.table
            ui = t.add_uri(uri)
            t.write_qname_prefix(self.w, ui, prefix if prefix is not None else "")

    def xsi_type(self, ev, st, frame):
        uri, prefix = ev[1], ev[3]
        p = st.find(("XSI_TYPE",))
        if p is None:
            if self.cfg.strict:
                self.fail("structure")
            raise EXIError("xsi:type outside the entry state")
        self.code(st, p)
        self.qname_prefix_only(uri, prefix)
        tq = self.write_type_value(ev)
        frame.state = p.nxt
        if tq is not None:
            self.s.type_switch(frame, tq)

    def write_type_value(self, ev):
        """Writes an xsi:type value as a QName (or a String with lexical values preserved)."""
        raw = ev[4]
        target = ev[5] if len(ev) > 5 else None
        t = self.s.table
        if self.cfg.lexical:
            if self.cfg.channels:
                ws = self.w
                ws_key = XSI_TYPE
                self.s.values.write_untyped(ws, raw, ws_key)
            else:
                self.s.values.write_untyped(self.w, raw, XSI_TYPE)
            return tuple(target) if target else None
        turi, tlocal = target
        tprefix = raw.split(":", 1)[0] if ":" in raw else ""
        ui = t.write_uri(self.w, turi)
        t.write_local(self.w, ui, tlocal)
        if self.cfg.prefixes:
            t.write_qname_prefix(self.w, ui, tprefix)
        return (turi, tlocal)

    def builtin_attribute(self, ev, st, frame):
        uri, local, prefix, raw = ev[1], ev[2], ev[3], ev[4]
        q = (uri, local)
        p = st.find(("AT",), lambda x: x.qname == q, levels=(1,))
        learned = p is not None
        if p is None:
            p = st.find(("AT_ANY",), levels=(2,))
        if p is None:
            self.fail("structure")
        self.code(st, p)
        if not learned:
            self.qname_parts(uri, local, prefix)
        elif self.cfg.prefixes:
            self.qname_prefix_only(uri, prefix)
        if q == XSI_TYPE:
            tq = self.write_type_value(ev)
            if not learned:
                frame.state.grammar.learn(st, p, q)
            frame.state = p.nxt
            if tq is not None:
                self.s.type_switch(frame, tq)
            return
        # built-in grammars are not schema-informed: attribute values are untyped strings
        self.value(q, STRING, None, False, raw)
        if not learned:
            frame.state.grammar.learn(st, p, q)
        frame.state = p.nxt

    def characters(self, text):
        frame = self.cur
        st = frame.state
        key = frame.qname
        p = st.find(("CH",), levels=(1,))
        if p is not None and p.rep is not None:
            parsed = self.s.values.parse(p.rep, text)
            if parsed is not None:
                self.code(st, p)
                self.value(key, p.rep, parsed, True, text)
                frame.state = p.nxt
                return
            if self.cfg.strict:
                self.fail("value", p.rep)
            u = st.find(("CH_UNTYPED",), levels=(2,))
            self.code(st, u)
            self.value(key, STRING, None, False, text)
            frame.state = u.nxt
            return
        if p is not None:
            # a built-in grammar's learned CH
            self.code(st, p)
            self.value(key, STRING, None, False, text)
            frame.state = p.nxt
            return
        p = st.find(("CH_UNTYPED",), levels=(1,))
        if p is None:
            p = st.find(("CH", "CH_UNTYPED"), levels=(2,))
        if p is None:
            self.fail("structure")
        self.code(st, p)
        self.value(key, STRING, None, False, text)
        if frame.builtin and p.kind == "CH":
            st.grammar.learn(st, p)
        frame.state = p.nxt


# ---------------------------------------------------------------------------------------------
# Decoder


class LazyStreams:
    """Byte source for compressed blocks: each group of channels opens its own DEFLATE stream
    the first time it needs a byte."""

    def __init__(self, data, pos):
        self.data = data
        self.pos = pos

    def open_stream(self):
        d = zlib.decompressobj(-15)
        out = d.decompress(self.data[self.pos :])
        if not d.eof:
            raise EXIError("truncated compressed stream")
        consumed = len(self.data) - self.pos - len(d.unused_data)
        self.pos += consumed
        return out


class GroupReader(Reader):
    """A byte-aligned reader whose bytes come from a lazily opened DEFLATE stream."""

    def __init__(self, streams):
        super().__init__(b"", True)
        self.streams = streams
        self.opened = False

    def byte(self):
        if not self.opened:
            self.data = self.streams.open_stream()
            self.pos = 0
            self.opened = True
        return Reader.byte(self)


class Decoder:
    def __init__(self, cfg, data, pos):
        self.cfg = cfg
        self.s = Session(cfg)
        self.out = []
        if cfg.compression:
            self.streams = LazyStreams(data, pos // 8)
            self.r = GroupReader(self.streams)
        else:
            self.r = Reader(data, cfg.aligned, pos)

    def code(self, state):
        w1, w2 = state.widths()
        a = self.r.nbit(w1)
        if a < len(state.l1):
            return state.l1[a]
        if a != len(state.l1) or not state.l2:
            raise EXIError("event code out of range")
        b = self.r.nbit(w2)
        if b >= len(state.l2):
            raise EXIError("event code out of range")
        e = state.l2[b]
        if isinstance(e, list):
            c = self.r.nbit(width(len(e)))
            if c >= len(e):
                raise EXIError("event code out of range")
            return e[c]
        return e

    def value(self, key, rep, typed):
        if self.cfg.channels:
            slot = {"v": None}
            self.pending.append((key, rep, typed, slot))
            self.count += 1
            return slot
        if typed:
            return self.s.values.read(self.r, rep, key)
        return self.s.values.read_untyped(self.r, key)

    def qname(self, uri=None, local=None):
        t = self.s.table
        if uri is None:
            uri = t.read_uri(self.r)
        ui = t.add_uri(uri)
        if local is None:
            local = t.read_local(self.r, ui)
        prefix = None
        if self.cfg.prefixes:
            prefix = t.read_qname_prefix(self.r, ui)
        return uri, local, prefix

    def run(self):
        cfg = self.cfg
        self.stack = []
        self.cur = Frame(self.s.doc, None, None, self.s.learning_fragment)
        self.out.append({"e": "SD"})
        self.pending = []
        self.count = 0
        self.block_events = []
        done = False
        while not done:
            done = self.step()
            if cfg.channels and (self.count >= cfg.block_size or done):
                self.read_values()
        return self.finish()

    def read_values(self):
        cfg = self.cfg
        order = []
        groups = {}
        for key, rep, typed, slot in self.pending:
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append((rep, typed, slot))
        total = len(self.pending)
        if cfg.compression:
            if total <= 100:
                plan = [order]
            else:
                plan = [[k for k in order if len(groups[k]) <= 100]]
                plan += [[k] for k in order if len(groups[k]) > 100]
            # the structure stream of this block was read through self.r
            for keys in plan:
                if not keys:
                    continue
                if total <= 100:
                    rd = self.r
                else:
                    rd = GroupReader(self.streams)
                self.read_channels(rd, keys, groups)
            self.r = GroupReader(self.streams)
        else:
            if total <= 100:
                plan = order
            else:
                plan = [k for k in order if len(groups[k]) <= 100]
                plan += [k for k in order if len(groups[k]) > 100]
            self.read_channels(self.r, plan, groups)
        self.pending = []
        self.count = 0

    def read_channels(self, rd, keys, groups):
        for key in keys:
            for rep, typed, slot in groups[key]:
                if typed:
                    slot["v"] = self.s.values.read(rd, rep, key)
                else:
                    slot["v"] = self.s.values.read_untyped(rd, key)

    def finish(self):
        out = []
        for ev in self.out:
            if "v" in ev and isinstance(ev["v"], dict) and set(ev["v"]) == {"v"}:
                ev = dict(ev)
                ev["v"] = ev["v"]["v"]
            out.append(ev)
        return out

    def step(self):
        frame = self.cur
        st = frame.state
        p = self.code(st)
        k = p.kind
        if k == "ED":
            self.out.append({"e": "ED"})
            return True
        if k in ("SE", "SE_URI", "SE_ANY"):
            if k == "SE":
                uri, local = p.qname
                _, _, prefix = self.qname(uri, local)
            elif k == "SE_URI":
                uri, local, prefix = self.qname(p.uri)
            else:
                uri, local, prefix = self.qname()
            q = (uri, local)
            if frame.builtin and k == "SE_ANY" and p in st.l2:
                st.grammar.learn(st, p, q)
            elif self.s.learning_fragment and st is self.s.doc and k == "SE_ANY":
                st.l1.insert(0, Prod("SE", p.nxt, qname=q))
            frame.state = p.nxt
            entry, info, builtin = self.s.element_entry(p, q)
            self.stack.append(frame)
            self.cur = Frame(entry, q, info, builtin)
            ev = {"e": "SE", "uri": uri, "local": local}
            if self.cfg.prefixes:
                ev["prefix"] = prefix
                self.pending_se = ev
            self.out.append(ev)
            return False
        if k == "EE":
            if frame.builtin and p in st.l2:
                st.grammar.learn(st, p)
            self.cur = self.stack.pop()
            self.out.append({"e": "EE"})
            return False
        if k == "NS":
            t = self.s.table
            uri = t.read_uri(self.r)
            ui = t.add_uri(uri)
            prefix = t.read_prefix_compact(self.r, ui)
            local_ns = self.r.boolean()
            if local_ns:
                se = self.pending_se
                se["prefix"] = prefix
            self.out.append(
                {"e": "NS", "uri": uri, "prefix": prefix, "local": local_ns}
            )
            frame.state = p.nxt
            return False
        if k == "CM":
            self.out.append({"e": "CM", "text": read_string(self.r)})
            frame.state = p.nxt
            return False
        if k == "PI":
            target = read_string(self.r)
            data = read_string(self.r)
            self.out.append({"e": "PI", "target": target, "data": data})
            frame.state = p.nxt
            return False
        if k in ("CH", "CH_UNTYPED"):
            key = frame.qname
            if k == "CH" and p.rep is not None:
                v = self.value(key, p.rep, True)
            else:
                v = self.value(key, STRING, False)
                if frame.builtin and k == "CH" and p in st.l2:
                    st.grammar.learn(st, p)
            self.out.append({"e": "CH", "v": v})
            frame.state = p.nxt
            return False
        if k == "XSI_TYPE":
            self.decode_xsi_type(p, frame, None)
            return False
        if k == "XSI_NIL":
            prefix = self._prefix_only(XSI_NS)
            b = self.r.boolean()
            ev = {
                "e": "AT",
                "uri": XSI_NS,
                "local": "nil",
                "v": {"b": "true" if b else "false"},
            }
            if self.cfg.prefixes:
                ev["prefix"] = prefix
            self.out.append(ev)
            frame.state = p.nxt
            if b:
                self.s.nil_switch(frame)
            return False
        if k in ("AT", "AT_UNTYPED"):
            uri, local = p.qname
            prefix = self._prefix_only(uri)
            if frame.builtin and (uri, local) == XSI_TYPE:
                self.decode_xsi_type(p, frame, prefix, learned=True)
                return False
            if k == "AT" and p.rep is not None:
                v = self.value((uri, local), p.rep, True)
            else:
                v = self.value((uri, local), STRING, False)
            self.emit_at(uri, local, prefix, v)
            frame.state = p.nxt
            return False
        if k in ("AT_URI", "AT_ANY", "AT_ANY_UNTYPED"):
            if k == "AT_URI":
                uri, local, prefix = self.qname(p.uri)
            else:
                uri, local, prefix = self.qname()
            q = (uri, local)
            if frame.builtin and q == XSI_TYPE:
                st.grammar.learn(st, p, q)
                self.decode_xsi_type(p, frame, prefix, learned=True, already=True)
                return False
            if k == "AT_ANY_UNTYPED" or frame.builtin:
                v = self.value(q, STRING, False)
            else:
                grep = self.s.global_attribute(q)
                v = (
                    self.value(q, grep, True)
                    if grep is not None
                    else self.value(q, STRING, False)
                )
            if frame.builtin and k == "AT_ANY":
                st.grammar.learn(st, p, q)
            self.emit_at(uri, local, prefix, v)
            frame.state = p.nxt
            return False
        raise EXIError("unhandled production " + k)

    def emit_at(self, uri, local, prefix, v):
        ev = {"e": "AT", "uri": uri, "local": local, "v": v}
        if self.cfg.prefixes:
            ev["prefix"] = prefix
        self.out.append(ev)

    def _prefix_only(self, uri):
        if not self.cfg.prefixes:
            return None
        t = self.s.table
        ui = t.add_uri(uri)
        return t.read_qname_prefix(self.r, ui)

    def decode_xsi_type(self, p, frame, prefix, learned=False, already=False):
        if prefix is None and not learned:
            prefix = self._prefix_only(XSI_NS)
        t = self.s.table
        if self.cfg.lexical:
            v = self.s.values.read_untyped(self.r, XSI_TYPE)
            tq = None
            rendered = v
        else:
            turi = t.read_uri(self.r)
            ui = t.add_uri(turi)
            tlocal = t.read_local(self.r, ui)
            q = {"uri": turi, "local": tlocal}
            if self.cfg.prefixes:
                q["prefix"] = t.read_qname_prefix(self.r, ui)
            tq = (turi, tlocal)
            rendered = {"q": q}
        ev = {"e": "AT", "uri": XSI_NS, "local": "type", "v": rendered}
        if self.cfg.prefixes:
            ev["prefix"] = prefix
        self.out.append(ev)
        if learned and not already and p.kind == "AT_ANY":
            frame.state.grammar.learn(frame.state, p, XSI_TYPE)
        frame.state = p.nxt
        if tq is not None:
            self.s.type_switch(frame, tq)

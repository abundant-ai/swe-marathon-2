"""EXI grammars (EXI 1.0 section 8): built-in grammars, and schema-informed element, type,
document and fragment grammars built from a SchemaSet."""

from .bits import width
from .strtab import XSI_NS
from .xsd import ComplexType, ElementDecl, ModelGroup, Particle, SimpleType, Wildcard

XSI_TYPE = (XSI_NS, "type")
XSI_NIL = (XSI_NS, "nil")


class Prod:
    """One production: a terminal and the state that follows (None ends the element)."""

    __slots__ = ("decl", "global_attr", "kind", "nxt", "order", "qname", "rep", "uri")

    def __init__(
        self, kind, nxt=None, qname=None, uri=None, rep=None, decl=None, order=0
    ):
        self.kind = kind
        self.nxt = nxt
        self.qname = qname
        self.uri = uri
        self.rep = rep
        self.decl = decl
        self.order = order
        self.global_attr = None

    def __repr__(self):
        return "Prod({} {})".format(self.kind, self.qname or self.uri or "")


class State:
    """A grammar state: first-level productions, then second-level productions; an entry of the
    second level may itself be a list (a group of third-level productions)."""

    __slots__ = ("builtin", "entry", "grammar", "l1", "l2", "label")

    def __init__(
        self, l1=None, l2=None, grammar=None, entry=False, builtin=False, label=""
    ):
        self.l1 = l1 if l1 is not None else []
        self.l2 = l2 if l2 is not None else []
        self.grammar = grammar
        self.entry = entry
        self.builtin = builtin
        self.label = label

    def widths(self):
        w1 = width(len(self.l1) + (1 if self.l2 else 0))
        w2 = width(len(self.l2))
        return w1, w2

    def code_of(self, prod):
        """Event code parts with their widths for a production of this state."""
        w1, w2 = self.widths()
        for i, p in enumerate(self.l1):
            if p is prod:
                return [(i, w1)]
        n1 = len(self.l1)
        for j, e in enumerate(self.l2):
            if e is prod:
                return [(n1, w1), (j, w2)]
            if isinstance(e, list):
                for k, p in enumerate(e):
                    if p is prod:
                        return [(n1, w1), (j, w2), (k, width(len(e)))]
        raise KeyError(prod)

    def find(self, kinds, pred=None, levels=(1, 2, 3)):
        """The first production of the given kinds, searching level 1, then 2, then 3."""
        if 1 in levels:
            for p in self.l1:
                if p.kind in kinds and (pred is None or pred(p)):
                    return p
        if 2 in levels:
            for e in self.l2:
                if (
                    not isinstance(e, list)
                    and e.kind in kinds
                    and (pred is None or pred(e))
                ):
                    return e
        if 3 in levels:
            for e in self.l2:
                if isinstance(e, list):
                    for p in e:
                        if p.kind in kinds and (pred is None or pred(p)):
                            return p
        return None


def _group(items):
    items = [x for x in items if x is not None]
    if not items:
        return None
    return items


def _l2(items):
    return [x for x in items if x is not None]


# ---------------------------------------------------------------------------------------------
# Built-in grammars (8.4)


class BuiltinElement:
    """A built-in element grammar (8.4.3), which learns as it is used."""

    def __init__(self, qname, opts):
        self.qname = qname
        self.opts = opts
        self.start = State(
            grammar=self, entry=True, builtin=True, label="StartTagContent"
        )
        self.content = State(grammar=self, builtin=True, label="ElementContent")
        o = opts
        cmpi = _group(
            [
                Prod("CM", self.content) if o.comments else None,
                Prod("PI", self.content) if o.pis else None,
            ]
        )
        self.start.l2 = _l2(
            [
                Prod("EE"),
                Prod("AT_ANY", self.start),
                Prod("NS", self.start) if o.prefixes else None,
                Prod("SE_ANY", self.content),
                Prod("CH", self.content),
                cmpi,
            ]
        )
        cmpi2 = _group(
            [
                Prod("CM", self.content) if o.comments else None,
                Prod("PI", self.content) if o.pis else None,
            ]
        )
        self.content.l1 = [Prod("EE")]
        self.content.l2 = _l2(
            [Prod("SE_ANY", self.content), Prod("CH", self.content), cmpi2]
        )

    def learn(self, state, prod, qname=None):
        """Apply the learning rules after prod matched in state."""
        k = prod.kind
        if k == "AT_ANY":
            if qname == XSI_TYPE and any(
                p.kind == "AT" and p.qname == XSI_TYPE for p in state.l1
            ):
                return
            state.l1.insert(0, Prod("AT", prod.nxt, qname=qname))
        elif k == "SE_ANY":
            state.l1.insert(0, Prod("SE", prod.nxt, qname=qname))
        elif (
            k == "CH"
            and prod not in state.l1
            and not any(p.kind == "CH" for p in state.l1)
        ):
            state.l1.insert(0, Prod("CH", prod.nxt))
        elif (
            k == "EE"
            and prod not in state.l1
            and not any(p.kind == "EE" for p in state.l1)
        ):
            state.l1.insert(0, Prod("EE"))


def builtin_document(opts):
    doc_end = State(label="DocEnd")
    doc_end.l1 = [Prod("ED")]
    doc_end.l2 = _l2(
        [
            Prod("CM", doc_end) if opts.comments else None,
            Prod("PI", doc_end) if opts.pis else None,
        ]
    )
    doc_content = State(label="DocContent")
    doc_content.l1 = [Prod("SE_ANY", doc_end)]
    g = _group(
        [
            Prod("CM", doc_content) if opts.comments else None,
            Prod("PI", doc_content) if opts.pis else None,
        ]
    )
    doc_content.l2 = _l2([g])
    return doc_content


def builtin_fragment(opts):
    frag = State(label="FragmentContent", builtin=True)
    frag.l1 = [Prod("SE_ANY", frag), Prod("ED")]
    frag.l2 = _l2(
        [
            Prod("CM", frag) if opts.comments else None,
            Prod("PI", frag) if opts.pis else None,
        ]
    )
    return frag


# ---------------------------------------------------------------------------------------------
# Proto-grammars as an automaton with empty moves


class NFA:
    def __init__(self):
        self.trans = []  # state -> list of (terminal key, payload, target)
        self.eps = []
        self.final = []
        self.phase = []  # "attr", "content-nt", or None

    def new(self, phase=None):
        self.trans.append([])
        self.eps.append([])
        self.final.append(False)
        self.phase.append(phase)
        return len(self.trans) - 1


class Frag:
    __slots__ = ("finals", "start")

    def __init__(self, start, finals):
        self.start = start
        self.finals = finals


def concat(nfa, a, b):
    for f in a.finals:
        nfa.final[f] = False
        nfa.eps[f].append(b.start)
    return Frag(a.start, b.finals)


class Builder:
    def __init__(self, schemas, reps, pos_counter):
        self.schemas = schemas
        self.reps = reps
        self.pos = pos_counter

    def particle(self, nfa, p, positions):
        def term():
            return self.term(nfa, p.term, positions)

        if p.max is None:
            copies = [term() for _ in range(p.min)]
            loop = term()
            for f in loop.finals:
                nfa.final[f] = False
                nfa.eps[f].append(loop.start)
            nfa.final[loop.start] = True
            loop = Frag(loop.start, [loop.start])
            copies.append(loop)
        else:
            # Bounded repetition. Each copy may lead to the next or, once enough copies are
            # present, straight to a shared exit; an optional copy may be skipped to the exit.
            # Skipping an optional copy and taking a later one accepts the same sequences as
            # taking the earlier one, so this yields the same normalized grammar as chaining
            # the copies one after another, with far smaller sets of states.
            copies = [term() for _ in range(p.max)]
            if not copies:
                s = nfa.new()
                nfa.final[s] = True
                return Frag(s, [s])
            exit_state = nfa.new()
            nfa.final[exit_state] = True
            for i, c in enumerate(copies):
                nxt = copies[i + 1] if i + 1 < len(copies) else None
                for f in c.finals:
                    nfa.final[f] = False
                    if nxt is not None:
                        nfa.eps[f].append(nxt.start)
                    if i + 1 >= p.min:
                        nfa.eps[f].append(exit_state)
                if i >= p.min:
                    nfa.eps[c.start].append(exit_state)
            return Frag(copies[0].start, [exit_state])
        if not copies:
            s = nfa.new()
            nfa.final[s] = True
            return Frag(s, [s])
        out = copies[0]
        for c in copies[1:]:
            out = concat(nfa, out, c)
        return out

    def term(self, nfa, t, positions):
        if isinstance(t, ElementDecl):
            pos = positions.setdefault(id(t), len(positions))
            s0 = nfa.new()
            s1 = nfa.new()
            nfa.final[s1] = True
            members = self.schemas.substitution_set(t)
            members = sorted(members, key=lambda e: (e.name, e.ns))
            for k, e in enumerate(members):
                nfa.trans[s0].append((("SE", e.qname), (e, (pos, k)), s1))
            return Frag(s0, [s1])
        if isinstance(t, Wildcard):
            pos = positions.setdefault(id(t), len(positions))
            s0 = nfa.new()
            s1 = nfa.new()
            nfa.final[s1] = True
            if t.constraint[0] in ("any", "not"):
                nfa.trans[s0].append((("SE_ANY",), (None, (pos, 0)), s1))
            else:
                for k, u in enumerate(t.listed_uris()):
                    nfa.trans[s0].append((("SE_URI", u), (u, (pos, k)), s1))
            return Frag(s0, [s1])
        if isinstance(t, ModelGroup):
            if t.compositor == "sequence":
                if not t.particles:
                    s = nfa.new()
                    nfa.final[s] = True
                    return Frag(s, [s])
                out = self.particle(nfa, t.particles[0], positions)
                for p in t.particles[1:]:
                    out = concat(nfa, out, self.particle(nfa, p, positions))
                return out
            if t.compositor == "choice":
                s = nfa.new()
                if not t.particles:
                    nfa.final[s] = True
                    return Frag(s, [s])
                finals = []
                for p in t.particles:
                    f = self.particle(nfa, p, positions)
                    nfa.eps[s].append(f.start)
                    finals.extend(f.finals)
                return Frag(s, finals)
            # all
            s = nfa.new()
            nfa.final[s] = True
            for p in t.particles:
                f = self.particle(nfa, p, positions)
                nfa.eps[s].append(f.start)
                for x in f.finals:
                    nfa.final[x] = False
                    nfa.eps[x].append(s)
            return Frag(s, [s])
        raise TypeError(t)

    def type_nfa(self, t, empty=False):
        """The proto-grammar of Type (or TypeEmpty) as an automaton; returns (nfa, start, content)
        where content is the state with index 'content' (8.5.4.4.1)."""
        nfa = NFA()
        if isinstance(t, SimpleType):
            s0 = nfa.new("content-nt")
            if empty:
                nfa.final[s0] = True
                return nfa, s0, s0
            s1 = nfa.new()
            nfa.final[s1] = True
            nfa.trans[s0].append((("CH",), self.reps.rep(t), s1))
            return nfa, s0, s0
        uses = sorted(t.attribute_uses, key=lambda u: (u.decl.name, u.decl.ns))
        grams = []
        for u in uses:
            a0 = nfa.new("attr")
            a1 = nfa.new("attr")
            nfa.final[a1] = True
            rep = self.reps.rep(u.decl.type)
            nfa.trans[a0].append((("AT", u.decl.qname), rep, a1))
            finals = [a1]
            if not u.required:
                nfa.final[a0] = True
                finals.append(a0)
            grams.append(Frag(a0, finals))
        if t.attribute_wildcard is not None:
            w0 = nfa.new("attr")
            w1 = nfa.new("attr")
            nfa.final[w0] = True
            nfa.final[w1] = True
            # G(n-1, 1) is never reached, but concatenation still joins it to the content: it is
            # the non-terminal with index 'content' and the source of Element(i, content2)
            grams.append(Frag(w0, [w0, w1]))
            wc = t.attribute_wildcard
            for g in grams:
                if wc.constraint[0] in ("any", "not"):
                    nfa.trans[g.start].append((("AT_ANY",), wc, g.start))
                else:
                    for u in wc.uris():
                        nfa.trans[g.start].append((("AT_URI", u), wc, g.start))
        if not grams:
            g0 = nfa.new("attr")
            nfa.final[g0] = True
            grams.append(Frag(g0, [g0]))
            content_nt = g0
        else:
            content_nt = None
        # the last attribute grammar's second non-terminal has index 'content'
        if content_nt is None:
            last = grams[-1]
            content_nt = last.start + 1
        nfa.phase[content_nt] = "content-nt"
        # content
        if empty or t.content == "empty":
            c0 = nfa.new()
            nfa.final[c0] = True
            content = Frag(c0, [c0])
        elif isinstance(t.content, SimpleType):
            c0 = nfa.new()
            c1 = nfa.new()
            nfa.final[c1] = True
            nfa.trans[c0].append((("CH",), self.reps.rep(t.content), c1))
            content = Frag(c0, [c1])
        else:
            first = len(nfa.trans)
            content = self.particle(nfa, t.content, {})
            if t.mixed:
                for s in range(first, len(nfa.trans)):
                    nfa.trans[s].append((("CH_UNTYPED",), None, s))
        out = grams[0]
        for g in grams[1:]:
            out = concat(nfa, out, g)
        out = concat(nfa, out, content)
        return nfa, out.start, content_nt


def closure(nfa, states):
    seen = set(states)
    stack = list(states)
    while stack:
        s = stack.pop()
        for t in nfa.eps[s]:
            if t not in seen:
                seen.add(t)
                stack.append(t)
    return frozenset(seen)


class Closures:
    """Memoised empty-move closures of an automaton, kept as bit sets."""

    def __init__(self, nfa):
        self.nfa = nfa
        self.memo = {}
        # states with a terminal or an end, and states of the attribute part
        self.core = 0
        self.attr = 0
        for s in range(len(nfa.trans)):
            if nfa.trans[s] or nfa.final[s]:
                self.core |= 1 << s
            if nfa.phase[s] is not None:
                self.attr |= 1 << s

    def one(self, s):
        c = self.memo.get(s)
        if c is None:
            c = 0
            for t in closure(self.nfa, [s]):
                c |= 1 << t
            self.memo[s] = c
        return c

    def of(self, states):
        out = 0
        for s in states:
            out |= self.one(s)
        return out

    def representative(self, key):
        """The smallest state whose own closure is the whole of key, or None."""
        for s in members(key):
            if self.one(s) == key:
                return s
        return None


def members(mask):
    """Indices of the set bits of mask, ascending."""
    out = []
    b = bin(mask)[:1:-1]
    i = b.find("1")
    while i >= 0:
        out.append(i)
        i = b.find("1", i + 1)
    return out


_KIND_RANK = {
    "AT": 0,
    "AT_URI": 1,
    "AT_ANY": 2,
    "SE": 3,
    "SE_URI": 4,
    "SE_ANY": 5,
    "EE": 6,
    "CH": 7,
    "CH_UNTYPED": 7,
}


class DState:
    """A normalized grammar state before undeclared productions are added."""

    __slots__ = ("cls", "index", "key", "prods")

    def __init__(self, key):
        self.key = key
        self.prods = []  # (kind, ident, payload, target DState or None)
        self.cls = None  # "start", "content", or "rest"
        self.index = 0


def _productions(nfa, key, get):
    groups = {}
    g_order = []
    final = False
    for s in members(key):
        if nfa.final[s]:
            final = True
        for k, payload, tgt in nfa.trans[s]:
            g = groups.get(k)
            if g is None:
                groups[k] = [payload, [tgt]]
                g_order.append(k)
            else:
                if k[0] in ("SE", "SE_URI") and payload[1] < g[0][1]:
                    g[0] = payload
                g[1].append(tgt)
    prods = [(k, groups[k][0], get(groups[k][1])) for k in g_order]
    if final:
        prods.append((("EE",), None, None))
    return _sort_prods(prods)


def normalize(nfa, start, content_nt):
    """Subset construction; equal closures are the same non-terminal."""
    clos = Closures(nfa)
    states = {}
    order = []
    worklist = []

    def get(targets):
        key = clos.of(targets)
        st = states.get(key)
        if st is None:
            st = DState(key)
            states[key] = st
            order.append(st)
            worklist.append(st)
        return st

    first = get([start])
    while worklist:
        st = worklist.pop()
        st.prods = _productions(nfa, st.key & clos.core, get)
    for st in order:
        st.cls = _classify(nfa, clos, st.key, content_nt)
    return first, order, clos, states


def _classify(nfa, clos, key, content_nt):
    if not key & clos.attr:
        return "rest"
    best = clos.representative(key)
    if best is None:
        return "rest"
    if best == content_nt:
        return "content"
    if nfa.phase[best] == "attr" and best < content_nt:
        return "start"
    return "rest"


def _sort_prods(prods):
    def k(p):
        key, payload, _ = p
        kind = key[0]
        r = _KIND_RANK[kind]
        if kind == "AT":
            return (r, key[1][1], key[1][0])
        if kind == "AT_URI":
            return (r, key[1], "")
        if kind in ("SE", "SE_URI"):
            return (r, payload[1], "")
        return (r, 0, "")

    return sorted(prods, key=k)


# ---------------------------------------------------------------------------------------------
# Schema-informed grammars


class Options:
    def __init__(
        self, strict=False, comments=False, pis=False, prefixes=False, lexical=False
    ):
        self.strict = strict
        self.comments = comments
        self.pis = pis
        self.prefixes = prefixes
        self.lexical = lexical


class SchemaGrammars:
    def __init__(self, schemas, reps, opts):
        self.schemas = schemas
        self.reps = reps
        self.opts = opts
        self.builder = Builder(schemas, reps, None)
        self.cores = {}
        self.element_cache = {}
        self.type_cache = {}

    # -- cores ----------------------------------------------------------------------------------
    def core(self, t, empty):
        key = (id(t), empty)
        c = self.cores.get(key)
        if c is None:
            nfa, start, content_nt = self.builder.type_nfa(t, empty)
            first, order, clos, table = normalize(nfa, start, content_nt)
            content = None
            for st in order:
                if st.cls == "content":
                    content = st
            if content is None:
                content = self._content_state(nfa, clos, table, content_nt)
            order = list(table.values())
            c = (first, order, content)
            self.cores[key] = c
        return c

    def _content_state(self, nfa, clos, table, content_nt):
        key = clos.one(content_nt)
        st = table.get(key)
        if st is not None:
            return st
        # the content non-terminal is not reachable: build its productions from the same table
        st = DState(key)

        pending = []

        def get(targets):
            k = clos.of(targets)
            t = table.get(k)
            if t is None:
                t = DState(k)
                table[k] = t
                t.cls = _classify(nfa, clos, k, content_nt)
                pending.append(t)
            return t

        st.prods = _productions(nfa, key & clos.core, get)
        while pending:
            t = pending.pop()
            t.prods = _productions(nfa, t.key & clos.core, get)
        st.cls = "content"
        return st

    # -- element and type grammars -------------------------------------------------------------
    def element_grammar(self, decl):
        t = decl.type
        castable = self.castable(t)
        key = ("E", id(t), decl.nillable, castable)
        g = self.element_cache.get(key)
        if g is None:
            g = self._augment(
                t, False, element=True, nillable=decl.nillable, castable=castable
            )
            self.element_cache[key] = g
        return g

    def type_grammar(self, t, empty=False):
        key = ("T", id(t), empty)
        g = self.type_cache.get(key)
        if g is None:
            g = self._augment(t, empty, element=False, nillable=False, castable=False)
            self.type_cache[key] = g
        return g

    def castable(self, t):
        if isinstance(t, SimpleType) and t.variety == "union":
            return True
        return self.schemas.has_named_subtypes(t)

    def _augment(self, t, empty, element, nillable, castable):
        first, order, content = self.core(t, empty)
        o = self.opts
        made = {}
        info = {"type": t, "empty": empty, "nillable": nillable}

        def state_for(ds):
            s = made.get(id(ds))
            if s is None:
                s = State(grammar=info, label="")
                made[id(ds)] = s
            return s

        all_states = list(order)
        if content not in all_states:
            all_states.append(content)
        content2 = State(grammar=info, label="content2")
        for ds in all_states:
            s = state_for(ds)
            s.entry = ds is first
            s.l1 = []
            for key, payload, tgt in ds.prods:
                kind = key[0]
                nxt = state_for(tgt) if tgt is not None else None
                if kind == "SE":
                    decl, order_key = payload
                    s.l1.append(
                        Prod("SE", nxt, qname=key[1], decl=decl, order=order_key)
                    )
                elif kind == "SE_URI":
                    s.l1.append(Prod("SE_URI", nxt, uri=key[1]))
                elif kind == "SE_ANY":
                    s.l1.append(Prod("SE_ANY", nxt))
                elif kind == "AT":
                    s.l1.append(Prod("AT", nxt, qname=key[1], rep=payload))
                elif kind == "AT_URI":
                    s.l1.append(Prod("AT_URI", nxt, uri=key[1]))
                elif kind == "AT_ANY":
                    s.l1.append(Prod("AT_ANY", nxt))
                elif kind == "CH":
                    s.l1.append(Prod("CH", nxt, rep=payload))
                elif kind == "CH_UNTYPED":
                    s.l1.append(Prod("CH_UNTYPED", nxt))
                elif kind == "EE":
                    s.l1.append(Prod("EE"))
        content2.l1 = list(state_for(content).l1)
        for ds in all_states:
            s = state_for(ds)
            if o.strict:
                s.l2 = []
                if element and s.entry:
                    s.l2 = _l2(
                        [
                            Prod("XSI_TYPE", s) if castable else None,
                            Prod("XSI_NIL", s) if nillable else None,
                        ]
                    )
                continue
            le = ds.cls in ("start", "content")
            has_ee = any(p.kind == "EE" for p in s.l1)
            l2 = []
            if le:
                if not has_ee:
                    l2.append(Prod("EE"))
                if s.entry:
                    l2.append(Prod("XSI_TYPE", s))
                    l2.append(Prod("XSI_NIL", s))
                l2.append(Prod("AT_ANY", s))
                untyped = [
                    Prod("AT_UNTYPED", p.nxt, qname=p.qname)
                    for p in s.l1
                    if p.kind == "AT"
                ]
                untyped.append(Prod("AT_ANY_UNTYPED", s))
                l2.append(untyped)
                if s.entry and o.prefixes:
                    l2.append(Prod("NS", s))
                l2.append(Prod("SE_ANY", content2))
                l2.append(Prod("CH_UNTYPED", content2))
                g = _group(
                    [
                        Prod("CM", content2) if o.comments else None,
                        Prod("PI", content2) if o.pis else None,
                    ]
                )
                if g:
                    l2.append(g)
            else:
                if not has_ee:
                    l2.append(Prod("EE"))
                l2.append(Prod("SE_ANY", s))
                l2.append(Prod("CH_UNTYPED", s))
                g = _group(
                    [
                        Prod("CM", s) if o.comments else None,
                        Prod("PI", s) if o.pis else None,
                    ]
                )
                if g:
                    l2.append(g)
            s.l2 = l2
        if not o.strict:
            has_ee = any(p.kind == "EE" for p in content2.l1)
            l2 = []
            if not has_ee:
                l2.append(Prod("EE"))
            l2.append(Prod("SE_ANY", content2))
            l2.append(Prod("CH_UNTYPED", content2))
            g = _group(
                [
                    Prod("CM", content2) if o.comments else None,
                    Prod("PI", content2) if o.pis else None,
                ]
            )
            if g:
                l2.append(g)
            content2.l2 = l2
        return state_for(first)

    # -- document and fragment grammars ---------------------------------------------------------
    def document(self):
        o = self.opts
        doc_end = State(label="DocEnd")
        doc_end.l1 = [Prod("ED")]
        doc_end.l2 = _l2(
            [
                Prod("CM", doc_end) if o.comments else None,
                Prod("PI", doc_end) if o.pis else None,
            ]
        )
        doc = State(label="DocContent")
        globals_ = sorted(
            (e for e in self.schemas.elements.values() if isinstance(e, ElementDecl)),
            key=lambda e: (e.name, e.ns),
        )
        doc.l1 = [Prod("SE", doc_end, qname=e.qname, decl=e) for e in globals_]
        doc.l1.append(Prod("SE_ANY", doc_end))
        g = _group(
            [
                Prod("CM", doc) if o.comments else None,
                Prod("PI", doc) if o.pis else None,
            ]
        )
        doc.l2 = _l2([g])
        return doc

    def fragment(self):
        o = self.opts
        frag = State(label="FragmentContent")
        by_q = {}
        for e in self.schemas.all_elements:
            by_q.setdefault(e.qname, []).append(e)
        prods = []
        for q in sorted(by_q, key=lambda q: (q[1], q[0])):
            decls = by_q[q]
            first = decls[0]
            same = all(
                self._same_type(d.type, first.type) and d.nillable == first.nillable
                for d in decls
            )
            p = Prod("SE", frag, qname=q, decl=first if same else None)
            if not same:
                p.decl = ("relaxed", q)
            prods.append(p)
        frag.l1 = prods + [Prod("SE_ANY", frag), Prod("ED")]
        frag.l2 = _l2(
            [
                Prod("CM", frag) if o.comments else None,
                Prod("PI", frag) if o.pis else None,
            ]
        )
        return frag

    def _same_type(self, a, b):
        if a is b:
            return True
        return a.qname is not None and a.qname == b.qname

    def element_fragment(self):
        """The relaxed Element Fragment grammar (8.5.3); its entry state."""
        if getattr(self, "_ef", None) is not None:
            return self._ef
        o = self.opts
        attrs = {}
        for a in self.schemas.all_attributes:
            attrs.setdefault(a.qname, []).append(a)
        a_prods = []
        for q in sorted(attrs, key=lambda q: (q[1], q[0])):
            ds = attrs[q]
            same = all(self._same_type(d.type, ds[0].type) for d in ds)
            rep = self.reps.rep(ds[0].type) if same else None
            a_prods.append((q, rep))
        by_q = {}
        for e in self.schemas.all_elements:
            by_q.setdefault(e.qname, []).append(e)
        e_list = []
        for q in sorted(by_q, key=lambda q: (q[1], q[0])):
            decls = by_q[q]
            first = decls[0]
            same = all(
                self._same_type(d.type, first.type) and d.nillable == first.nillable
                for d in decls
            )
            e_list.append((q, first if same else ("relaxed", q)))
        ef0 = State(grammar={"relaxed": True}, entry=True, label="ElementFragment0")
        ef1 = State(grammar={"relaxed": True}, label="ElementFragment1")
        ef2 = State(grammar={"relaxed": True}, label="ElementFragment2")
        ef0.l1 = [
            Prod("AT", ef0, qname=q, rep=rep if rep is not None else _string_rep())
            for q, rep in a_prods
        ]
        ef0.l1.append(Prod("AT_ANY", ef0))
        for st in (ef0, ef1, ef2):
            if st is not ef0:
                st.l1 = []
            st.l1 += [Prod("SE", ef2, qname=q, decl=d) for q, d in e_list]
            st.l1 += [Prod("SE_ANY", ef2), Prod("EE"), Prod("CH_UNTYPED", ef2)]
        # undeclared productions: treated as nillable with named sub-types (8.5.3)
        te0 = State(
            grammar={"relaxed": True, "empty": True}, entry=True, label="EFTypeEmpty0"
        )
        te1 = State(grammar={"relaxed": True, "empty": True}, label="EFTypeEmpty1")
        te0.l1 = [
            Prod("AT", te0, qname=q, rep=rep if rep is not None else _string_rep())
            for q, rep in a_prods
        ]
        te0.l1 += [Prod("AT_ANY", te0), Prod("EE")]
        te1.l1 = [Prod("EE")]
        self._ef_empty = te0
        if o.strict:
            ef0.l2 = [Prod("XSI_TYPE", ef0), Prod("XSI_NIL", ef0)]
        else:
            for st, le in ((ef0, True), (ef1, False), (ef2, False)):
                st.l2 = self._undeclared(st, le, ef2 if le else st)
            te0.l2 = self._undeclared(te0, True, te1)
            te1.l2 = self._undeclared(te1, False, te1)
        self._ef = ef0
        return ef0

    def _undeclared(self, s, le, target):
        o = self.opts
        l2 = []
        if not any(p.kind == "EE" for p in s.l1):
            l2.append(Prod("EE"))
        if le:
            if s.entry:
                l2 += [Prod("XSI_TYPE", s), Prod("XSI_NIL", s)]
            l2.append(Prod("AT_ANY", s))
            untyped = [
                Prod("AT_UNTYPED", p.nxt, qname=p.qname) for p in s.l1 if p.kind == "AT"
            ]
            untyped.append(Prod("AT_ANY_UNTYPED", s))
            l2.append(untyped)
            if s.entry and o.prefixes:
                l2.append(Prod("NS", s))
        l2.append(Prod("SE_ANY", target))
        l2.append(Prod("CH_UNTYPED", target))
        g = _group(
            [
                Prod("CM", target) if o.comments else None,
                Prod("PI", target) if o.pis else None,
            ]
        )
        if g:
            l2.append(g)
        return l2


def _string_rep():
    from .types import STRING

    return STRING


def iter_states(entry):
    """Every state reachable from entry within one grammar (for diagnostics)."""
    seen = {}
    stack = [entry]
    while stack:
        s = stack.pop()
        if id(s) in seen:
            continue
        seen[id(s)] = s
        for p in s.l1:
            if p.nxt is not None and p.kind not in ("SE",):
                stack.append(p.nxt)
    return list(seen.values())


__all__ = [
    "XSI_NIL",
    "XSI_TYPE",
    "BuiltinElement",
    "ComplexType",
    "Options",
    "Particle",
    "Prod",
    "SchemaGrammars",
    "State",
    "builtin_document",
    "builtin_fragment",
]

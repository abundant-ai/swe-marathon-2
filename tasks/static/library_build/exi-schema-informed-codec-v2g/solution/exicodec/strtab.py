"""The EXI string table (EXI 1.0 section 7.3 and appendix D)."""

from .bits import EXIError, width

XML_NS = "http://www.w3.org/XML/1998/namespace"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XSD_NS = "http://www.w3.org/2001/XMLSchema"

XSD_LOCAL_NAMES = [
    "ENTITIES",
    "ENTITY",
    "ID",
    "IDREF",
    "IDREFS",
    "NCName",
    "NMTOKEN",
    "NMTOKENS",
    "NOTATION",
    "Name",
    "QName",
    "anySimpleType",
    "anyType",
    "anyURI",
    "base64Binary",
    "boolean",
    "byte",
    "date",
    "dateTime",
    "decimal",
    "double",
    "duration",
    "float",
    "gDay",
    "gMonth",
    "gMonthDay",
    "gYear",
    "gYearMonth",
    "hexBinary",
    "int",
    "integer",
    "language",
    "long",
    "negativeInteger",
    "nonNegativeInteger",
    "nonPositiveInteger",
    "normalizedString",
    "positiveInteger",
    "short",
    "string",
    "time",
    "token",
    "unsignedByte",
    "unsignedInt",
    "unsignedLong",
    "unsignedShort",
]


def write_chars(w, s):
    """Code points of s as Unsigned Integers (no restricted character set)."""
    for ch in s:
        w.uint(ord(ch))


def read_chars(r, n):
    out = []
    for _ in range(n):
        cp = r.uint()
        if cp > 0x10FFFF:
            raise EXIError("code point out of range")
        out.append(chr(cp))
    return "".join(out)


def write_string(w, s):
    w.uint(len(s))
    write_chars(w, s)


def read_string(r):
    return read_chars(r, r.uint())


class StringTable:
    def __init__(
        self,
        schema_uris=(),
        schema_locals=None,
        schema_informed=False,
        max_length=None,
        capacity=None,
    ):
        self.uris = ["", XML_NS, XSI_NS]
        if schema_informed:
            self.uris.append(XSD_NS)
        for u in sorted(set(schema_uris)):
            if u not in self.uris:
                self.uris.append(u)
        self.uri_index = {u: i for i, u in enumerate(self.uris)}
        self.prefixes = {0: [""], 1: ["xml"], 2: ["xsi"]}
        locals_init = {1: ["base", "id", "lang", "space"], 2: ["nil", "type"]}
        if schema_informed:
            locals_init[3] = list(XSD_LOCAL_NAMES)
        for uri, names in (schema_locals or {}).items():
            i = self.uri_index[uri]
            locals_init[i] = sorted(set(locals_init.get(i, [])) | set(names))
        self.locals = {i: sorted(v) for i, v in locals_init.items()}
        self.local_index = {
            i: {n: k for k, n in enumerate(v)} for i, v in self.locals.items()
        }
        self.max_length = max_length
        self.capacity = capacity
        self.global_values = []  # slot -> (string, local key, local id)
        self.global_index = {}
        self.global_id = 0
        self.local_values = {}  # key -> list of strings or None (unassigned)
        self.local_value_index = {}  # key -> {string: id}

    # -- uri partition ------------------------------------------------------------------------
    def write_uri(self, w, uri):
        m = len(self.uris)
        i = self.uri_index.get(uri)
        if i is not None:
            w.nbit(i + 1, width(m + 1))
            return i
        w.nbit(0, width(m + 1))
        write_string(w, uri)
        return self.add_uri(uri)

    def read_uri(self, r):
        m = len(self.uris)
        v = r.nbit(width(m + 1))
        if v:
            if v - 1 >= m:
                raise EXIError("uri compact identifier out of range")
            return self.uris[v - 1]
        uri = read_string(r)
        self.add_uri(uri)
        return uri

    def add_uri(self, uri):
        if uri in self.uri_index:
            return self.uri_index[uri]
        self.uri_index[uri] = len(self.uris)
        self.uris.append(uri)
        return len(self.uris) - 1

    # -- local names ------------------------------------------------------------------------
    def write_local(self, w, uri_id, name):
        part = self.locals.setdefault(uri_id, [])
        idx = self.local_index.setdefault(uri_id, {})
        k = idx.get(name)
        if k is not None:
            w.uint(0)
            w.nbit(k, width(len(part)))
            return
        w.uint(len(name) + 1)
        write_chars(w, name)
        idx[name] = len(part)
        part.append(name)

    def read_local(self, r, uri_id):
        part = self.locals.setdefault(uri_id, [])
        idx = self.local_index.setdefault(uri_id, {})
        n = r.uint()
        if n == 0:
            k = r.nbit(width(len(part)))
            if k >= len(part):
                raise EXIError("local-name compact identifier out of range")
            return part[k]
        name = read_chars(r, n - 1)
        idx[name] = len(part)
        part.append(name)
        return name

    # -- prefixes -----------------------------------------------------------------------------
    def prefix_part(self, uri_id):
        return self.prefixes.setdefault(uri_id, [])

    def write_prefix_compact(self, w, uri_id, prefix):
        part = self.prefix_part(uri_id)
        m = len(part)
        if prefix in part:
            w.nbit(part.index(prefix) + 1, width(m + 1))
            return
        w.nbit(0, width(m + 1))
        write_string(w, prefix)
        part.append(prefix)

    def read_prefix_compact(self, r, uri_id):
        part = self.prefix_part(uri_id)
        m = len(part)
        v = r.nbit(width(m + 1))
        if v:
            if v - 1 >= m:
                raise EXIError("prefix compact identifier out of range")
            return part[v - 1]
        p = read_string(r)
        part.append(p)
        return p

    def write_qname_prefix(self, w, uri_id, prefix):
        part = self.prefix_part(uri_id)
        n = len(part) or 1
        k = part.index(prefix) if prefix in part else 0
        w.nbit(k, width(n))

    def read_qname_prefix(self, r, uri_id):
        part = self.prefix_part(uri_id)
        n = len(part) or 1
        k = r.nbit(width(n))
        return part[k] if k < len(part) else None

    # -- values -------------------------------------------------------------------------------
    def lookup_value(self, key, s):
        k = self.local_value_index.get(key, {}).get(s)
        if k is not None:
            return ("local", k)
        g = self.global_index.get(s)
        if g is not None:
            return ("global", g)
        return None

    def write_value(self, w, key, s, write_literal):
        hit = self.lookup_value(key, s)
        if hit is not None:
            kind, k = hit
            if kind == "local":
                w.uint(0)
                w.nbit(k, width(len(self.local_values[key])))
            else:
                w.uint(1)
                w.nbit(k, width(len(self.global_values)))
            return
        w.uint(len(s) + 2)
        write_literal(w, s)
        self.add_value(key, s)

    def read_value(self, r, key, read_literal):
        n = r.uint()
        if n == 0:
            part = self.local_values.get(key, [])
            k = r.nbit(width(len(part)))
            if k >= len(part) or part[k] is None:
                raise EXIError("local value compact identifier not assigned")
            return part[k]
        if n == 1:
            k = r.nbit(width(len(self.global_values)))
            if k >= len(self.global_values):
                raise EXIError("global value compact identifier out of range")
            return self.global_values[k][0]
        s = read_literal(r, n - 2)
        self.add_value(key, s)
        return s

    def add_value(self, key, s):
        if self.capacity == 0 or len(s) == 0:
            return
        if self.max_length is not None and len(s) > self.max_length:
            return
        part = self.local_values.setdefault(key, [])
        lidx = self.local_value_index.setdefault(key, {})
        lid = len(part)
        part.append(s)
        lidx[s] = lid
        g = self.global_id
        if g < len(self.global_values):
            old, okey, olid = self.global_values[g]
            self.local_values[okey][olid] = None
            oi = self.local_value_index[okey]
            if oi.get(old) == olid:
                del oi[old]
            if self.global_index.get(old) == g:
                del self.global_index[old]
            self.global_values[g] = (s, key, lid)
        else:
            self.global_values.append((s, key, lid))
        self.global_index[s] = g
        self.global_id += 1
        if self.capacity is not None and self.global_id == self.capacity:
            self.global_id = 0

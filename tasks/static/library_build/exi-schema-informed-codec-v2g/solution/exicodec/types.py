"""EXI datatype representations (EXI 1.0 section 7): choosing one for a simple type, checking that
a lexical value can be represented, and writing and reading it."""

import base64
import binascii
import re

from .bits import EXIError, width
from .strtab import XSD_NS

EXI_NS = "http://www.w3.org/2009/exi"
WS = " \t\n\r"

DATETIME_KINDS = (
    "dateTime",
    "time",
    "date",
    "gYearMonth",
    "gYear",
    "gMonthDay",
    "gDay",
    "gMonth",
)

# Table 7-2: restricted character sets used when lexical values are preserved.
_LEX_SETS = {
    "base64Binary": "\t\n\r +/0123456789=ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "hexBinary": "\t\n\r 0123456789ABCDEFabcdef",
    "boolean": "\t\n\r 01aeflrstu",
    "dateTime": "\t\n\r +-.0123456789:TZ",
    "decimal": "\t\n\r +-.0123456789",
    "double": "\t\n\r +-.0123456789EFINae",
    "integer": "\t\n\r +-0123456789",
}

FLOAT_MANTISSA_MIN = -(2**63)
FLOAT_MANTISSA_MAX = 2**63 - 1
FLOAT_EXP_MAX = 2**14 - 1
FLOAT_SPECIAL = -(2**14)


def collapse(s):
    return " ".join(s.split())


class Rep:
    """A datatype representation. kind is one of: string, enum, boolean, decimal, double, integer,
    unsigned, nbit, datetime, base64Binary, hexBinary, list, qname."""

    def __init__(self, kind, **kw):
        self.kind = kind
        self.charset = None  # sorted list of characters for restricted strings
        self.charset_index = None
        self.values = None  # enumeration values (lexical, as written in the schema)
        self.base = None  # the Rep enumeration values are compared under
        self.lo = None
        self.hi = None
        self.n = 0
        self.dt = None  # date-time variant
        self.item = None  # list item Rep
        self.pattern_bool = False
        for k, v in kw.items():
            setattr(self, k, v)
        if self.charset is not None:
            self.charset_index = {c: i for i, c in enumerate(self.charset)}


STRING = Rep("string")


# ---------------------------------------------------------------------------------------------
# Choosing a representation


def builtin_ancestor(st, names):
    for t in st.ancestors():
        if t.builtin and t.name in names:
            return t.name
    return None


def _lexical_charset(name):
    if name in _LEX_SETS:
        return Rep("string", charset=sorted(_LEX_SETS[name]))
    return Rep("string")


def effective_enumeration(st):
    for t in st.ancestors():
        if t.enumeration is not None:
            return t
    return None


def _default_kind(st):
    """The built-in EXI representation name of the closest built-in ancestor (Table 7-1)."""
    for t in st.ancestors():
        if not t.builtin:
            continue
        n = t.name
        if n in ("base64Binary", "hexBinary", "boolean", "decimal", "string"):
            return n
        if n in ("float", "double"):
            return "double"
        if n == "integer":
            return "integer"
        if n in DATETIME_KINDS:
            return "dateTime:" + n
        if n == "anySimpleType":
            return "string"
    return "string"


class RepFactory:
    def __init__(self, schemas, lexical=False, dtr=None):
        self.schemas = schemas
        self.lexical = lexical
        self.dtr = dtr or {}  # {type qname: representation qname}
        self.cache = {}

    def rep(self, st):
        r = self.cache.get(id(st))
        if r is None:
            r = self._rep(st)
            self.cache[id(st)] = r
        return r

    def _rep(self, st):
        if st.variety == "union":
            return STRING
        if st.variety == "list":
            item = self.rep(st.item)
            if self.lexical:
                return Rep("string", charset=item.charset) if item.charset else STRING
            return Rep("list", item=item)
        if self.lexical:
            return self._lexical(st)
        # closest ancestor carrying a representation: a mapped type, an enumeration, or a built-in
        for t in st.ancestors():
            q = t.qname
            if q is not None and q in self.dtr:
                return self._builtin_rep(dtr_target(self.dtr[q]), st)
            if t.enumeration is not None and not self._is_qname_like(st):
                base = self._rep_skipping_enum(t)
                return Rep(
                    "enum",
                    values=[v for v, _ in t.enumeration],
                    base=base,
                    ns_maps=[m for _, m in t.enumeration],
                )
            if t.builtin:
                break
        return self._builtin_rep(_default_kind(st), st)

    def _is_qname_like(self, st):
        return builtin_ancestor(st, ("QName", "NOTATION")) is not None

    def _rep_skipping_enum(self, t):
        """The representation of an enumeration's base type, used to compare values."""
        base = t.base
        if base is None:
            return STRING
        return self.rep(base)

    def _lexical(self, st):
        kind = _default_kind(st)
        if kind.startswith("dateTime:"):
            return _lexical_charset("dateTime")
        if kind == "string":
            return STRING
        return _lexical_charset(kind)

    def _builtin_rep(self, kind, st):
        if kind.startswith("dateTime:"):
            return Rep("datetime", dt=kind.split(":", 1)[1])
        if kind == "string":
            cs = restricted_charset(st)
            return Rep("string", charset=cs) if cs else STRING
        if kind == "boolean":
            has_pattern = any(t.patterns for t in st.ancestors())
            return Rep("boolean", pattern_bool=has_pattern)
        if kind == "decimal":
            return Rep("decimal")
        if kind == "double":
            return Rep("double")
        if kind in ("base64Binary", "hexBinary"):
            return Rep(kind)
        if kind == "integer":
            if builtin_ancestor(st, ("integer",)) is None:
                return Rep("integer")
            lo, hi = integer_bounds(st)
            if lo is not None and hi is not None and hi - lo + 1 <= 4096:
                return Rep("nbit", lo=lo, hi=hi, n=width(hi - lo + 1))
            if lo is not None and lo >= 0:
                return Rep("unsigned")
            return Rep("integer")
        raise EXIError("unknown representation " + kind)


def dtr_target(name):
    """Map a datatype representation qname to a representation kind name."""
    uri, local = name
    if uri != EXI_NS:
        raise EXIError("unsupported datatype representation {{{}}}{}".format(*name))
    if local in (
        "base64Binary",
        "hexBinary",
        "boolean",
        "decimal",
        "double",
        "integer",
        "string",
    ):
        return local
    if local in DATETIME_KINDS:
        return "dateTime:" + local
    raise EXIError("unsupported datatype representation {{{}}}{}".format(*name))


def integer_bounds(st):
    lo = None
    hi = None
    for t in st.ancestors():
        for attr, sign in (("min_incl", 0), ("min_excl", 1)):
            v = getattr(t, attr)
            if v is not None:
                b = int(str(v).strip()) + sign
                lo = b if lo is None else max(lo, b)
        for attr, sign in (("max_incl", 0), ("max_excl", -1)):
            v = getattr(t, attr)
            if v is not None:
                b = int(str(v).strip()) + sign
                hi = b if hi is None else min(hi, b)
    return lo, hi


# ---------------------------------------------------------------------------------------------
# Restricted character sets from patterns (appendix E)


class _NoSet(Exception):
    pass


def restricted_charset(st):
    target = None
    for t in st.ancestors():
        if t.patterns:
            target = t
            break
    if target is None or target.builtin:
        return None
    if builtin_ancestor(st, ("string",)) is None:
        return None
    chars = set()
    try:
        for p in target.patterns:
            chars |= RegexChars(p).parse()
    except _NoSet:
        return None
    if len(chars) >= 256 or any(ord(c) > 0xFFFF for c in chars):
        return None
    return sorted(chars)


_SINGLE_ESC = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "\\": "\\",
    "|": "|",
    ".": ".",
    "-": "-",
    "^": "^",
    "?": "?",
    "*": "*",
    "+": "+",
    "{": "{",
    "}": "}",
    "(": "(",
    ")": ")",
    "[": "[",
    "]": "]",
}
_LARGE = 0x110000


class RegexChars:
    """The set of characters a pattern can use (appendix E); raises _NoSet when there is none."""

    def __init__(self, s):
        self.s = s
        self.i = 0

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else None

    def take(self):
        c = self.s[self.i]
        self.i += 1
        return c

    def parse(self):
        out = self.regexp()
        if self.i != len(self.s):
            raise _NoSet()
        return out

    def regexp(self):
        out = self.branch()
        while self.peek() == "|":
            self.take()
            out |= self.branch()
        return out

    def branch(self):
        out = set()
        while self.peek() is not None and self.peek() not in "|)":
            out |= self.atom()
            self.quantifier()
        return out

    def quantifier(self):
        c = self.peek()
        if c in ("?", "*", "+"):
            self.take()
        elif c == "{":
            while self.take() != "}":
                pass

    def atom(self):
        c = self.take()
        if c == "(":
            out = self.regexp()
            if self.peek() != ")":
                raise _NoSet()
            self.take()
            return out
        if c == "[":
            return self.char_class_expr()
        if c == "\\":
            return self.escape()
        if c == ".":
            raise _NoSet()
        return {c}

    def escape(self):
        c = self.take()
        if c in _SINGLE_ESC:
            return {_SINGLE_ESC[c]}
        if c == "s":
            return {" ", "\t", "\n", "\r"}
        raise _NoSet()

    def char_class_expr(self):
        negate = False
        if self.peek() == "^":
            self.take()
            negate = True
        chars = set()
        first = True
        while True:
            c = self.peek()
            if c is None:
                raise _NoSet()
            if c == "]" and not first:
                self.take()
                break
            if c == "-" and self.s[self.i + 1 : self.i + 2] == "[":
                self.take()
                self.take()
                sub = self.char_class_expr()
                chars -= sub
                if self.peek() != "]":
                    raise _NoSet()
                self.take()
                break
            first = False
            lo = self.class_char()
            if isinstance(lo, set):
                chars |= lo
                continue
            if self.peek() == "-" and self.s[self.i + 1 : self.i + 2] not in ("]", "["):
                self.take()
                hi = self.class_char()
                if isinstance(hi, set):
                    raise _NoSet()
                for cp in range(ord(lo), ord(hi) + 1):
                    chars.add(chr(cp))
                    if len(chars) > 4096:
                        raise _NoSet()
            else:
                chars.add(lo)
        if negate:
            raise _NoSet()
        return chars

    def class_char(self):
        c = self.take()
        if c == "\\":
            e = self.take()
            if e in _SINGLE_ESC:
                return _SINGLE_ESC[e]
            if e == "s":
                return {" ", "\t", "\n", "\r"}
            raise _NoSet()
        return c


# ---------------------------------------------------------------------------------------------
# Lexical parsing: each returns a parsed value or None when the value cannot be represented.

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_DEC_RE = re.compile(r"^([+-]?)([0-9]*)(?:\.([0-9]*))?$")


def parse_integer(s):
    s = s.strip(WS)
    if not _INT_RE.match(s):
        return None
    return int(s)


def parse_decimal(s):
    s = s.strip(WS)
    m = _DEC_RE.match(s)
    if not m or (not m.group(2) and not m.group(3)):
        return None
    neg = m.group(1) == "-"
    integral = int(m.group(2) or "0")
    frac = m.group(3) or ""
    rev = int(frac[::-1]) if frac else 0
    if integral == 0 and rev == 0:
        neg = False
    return (neg, integral, rev)


def parse_double(s):
    s = s.strip(WS)
    if s == "INF":
        return (1, FLOAT_SPECIAL)
    if s == "-INF":
        return (-1, FLOAT_SPECIAL)
    if s == "NaN":
        return (0, FLOAT_SPECIAL)
    m = re.match(r"^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?$", s)
    if not m or (not m.group(2) and not m.group(3)):
        return None
    digits = (m.group(2) or "") + (m.group(3) or "")
    mant = int(digits) if digits else 0
    if m.group(1) == "-":
        mant = -mant
    exp = int(m.group(4)) if m.group(4) else 0
    exp -= len(m.group(3) or "")
    if not (FLOAT_MANTISSA_MIN <= mant <= FLOAT_MANTISSA_MAX):
        return None
    if not (-FLOAT_EXP_MAX <= exp <= FLOAT_EXP_MAX):
        return None
    # written in the canonical form: no trailing zeros in the mantissa, and exponent 0 for zero
    if mant == 0:
        return (0, 0)
    while mant % 10 == 0:
        mant //= 10
        exp += 1
    return (mant, exp)


def parse_boolean(s):
    s = s.strip(WS)
    if s in ("true", "false", "1", "0"):
        return s
    return None


_TZ = r"(Z|[+-][0-9]{2}:[0-9]{2})?"
_DT_RES = {
    "dateTime": re.compile(
        r"^(-?[0-9]{4,})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]+))?"
        + _TZ
        + "$"
    ),
    "time": re.compile(r"^([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]+))?" + _TZ + "$"),
    "date": re.compile(r"^(-?[0-9]{4,})-([0-9]{2})-([0-9]{2})" + _TZ + "$"),
    "gYearMonth": re.compile(r"^(-?[0-9]{4,})-([0-9]{2})" + _TZ + "$"),
    "gYear": re.compile(r"^(-?[0-9]{4,})" + _TZ + "$"),
    "gMonthDay": re.compile(r"^--([0-9]{2})-([0-9]{2})" + _TZ + "$"),
    "gDay": re.compile(r"^---([0-9]{2})" + _TZ + "$"),
    "gMonth": re.compile(r"^--([0-9]{2})" + _TZ + "$"),
}


def _tz(s):
    if s is None:
        return None
    if s == "Z":
        return 0
    sign = -1 if s[0] == "-" else 1
    h = int(s[1:3])
    m = int(s[4:6])
    if h > 14 or m > 59 or (h == 14 and m != 0):
        raise ValueError
    return sign * (h * 64 + m)


def parse_datetime(kind, s):
    """Returns a dict of the EXI date-time components, or None."""
    s = s.strip(WS)
    m = _DT_RES[kind].match(s)
    if not m:
        return None
    g = m.groups()
    try:
        d = {
            "year": None,
            "month": None,
            "day": None,
            "time": None,
            "frac": None,
            "tz": None,
        }
        if kind == "dateTime":
            d["year"], d["month"], d["day"] = int(g[0]), int(g[1]), int(g[2])
            h, mi, se = int(g[3]), int(g[4]), int(g[5])
            d["time"] = (h, mi, se)
            d["frac"] = g[6]
            d["tz"] = _tz(g[7])
        elif kind == "time":
            h, mi, se = int(g[0]), int(g[1]), int(g[2])
            d["time"] = (h, mi, se)
            d["frac"] = g[3]
            d["tz"] = _tz(g[4])
        elif kind == "date":
            d["year"], d["month"], d["day"] = int(g[0]), int(g[1]), int(g[2])
            d["tz"] = _tz(g[3])
        elif kind == "gYearMonth":
            d["year"], d["month"] = int(g[0]), int(g[1])
            d["tz"] = _tz(g[2])
        elif kind == "gYear":
            d["year"] = int(g[0])
            d["tz"] = _tz(g[1])
        elif kind == "gMonthDay":
            d["month"], d["day"] = int(g[0]), int(g[1])
            d["tz"] = _tz(g[2])
        elif kind == "gDay":
            d["day"] = int(g[0])
            d["tz"] = _tz(g[1])
        elif kind == "gMonth":
            d["month"] = int(g[0])
            d["tz"] = _tz(g[1])
    except ValueError:
        return None
    if d["month"] is not None and not 1 <= d["month"] <= 12:
        return None
    if d["day"] is not None and not 1 <= d["day"] <= 31:
        return None
    if d["time"] is not None:
        h, mi, se = d["time"]
        if h > 23 or mi > 59 or se > 59:
            return None
    if d["year"] is not None and g[0].startswith("0") and len(g[0]) > 4:
        return None
    return d


def parse_binary(kind, s):
    if kind == "hexBinary":
        t = s.strip(WS)
        if len(t) % 2 or not re.match(r"^[0-9A-Fa-f]*$", t):
            return None
        return bytes.fromhex(t)
    t = "".join(s.split())
    if len(t) % 4 or not re.match(r"^[A-Za-z0-9+/]*={0,2}$", t):
        return None
    try:
        return base64.b64decode(t, validate=True)
    except (binascii.Error, ValueError):
        return None


# ---------------------------------------------------------------------------------------------
# Value coding


class ValueCoder:
    """Writes and reads typed values. String values go through the value string table."""

    def __init__(self, table):
        self.table = table

    # -- checking -------------------------------------------------------------------------------
    def parse(self, rep, s, nsmap=None):
        """A parsed value for the representation, or None when it cannot represent s."""
        k = rep.kind
        if k == "string":
            return s
        if k == "enum":
            return self._enum_index(rep, s)
        if k == "boolean":
            b = parse_boolean(s)
            if b is None:
                return None
            if rep.pattern_bool:
                return {"false": 0, "0": 1, "true": 2, "1": 3}[b]
            return 1 if b in ("true", "1") else 0
        if k == "decimal":
            return parse_decimal(s)
        if k == "double":
            return parse_double(s)
        if k == "integer":
            return parse_integer(s)
        if k == "unsigned":
            v = parse_integer(s)
            return v if v is not None and v >= 0 else None
        if k == "nbit":
            v = parse_integer(s)
            if v is None or v < rep.lo or v > rep.hi:
                return None
            return v
        if k == "datetime":
            return parse_datetime(rep.dt, s)
        if k in ("base64Binary", "hexBinary"):
            return parse_binary(k, s)
        if k == "list":
            items = s.split()
            out = []
            for it in items:
                p = self.parse(rep.item, it)
                if p is None:
                    return None
                out.append((it, p))
            return out
        raise EXIError("cannot parse for " + k)

    def _enum_index(self, rep, s):
        base = rep.base
        target = self.parse(base, s)
        if target is None:
            return None
        for i, v in enumerate(rep.values):
            pv = self.parse(base, v)
            if pv is not None and _same_value(base, pv, target):
                return i
        return None

    # -- writing --------------------------------------------------------------------------------
    def write(self, w, rep, parsed, key):
        k = rep.kind
        if k == "string":
            self.table.write_value(
                w, key, parsed, lambda ww, s: write_literal(ww, rep, s)
            )
        elif k == "enum":
            w.nbit(parsed, width(len(rep.values)))
        elif k == "boolean":
            w.nbit(parsed, 2 if rep.pattern_bool else 1)
        elif k == "decimal":
            neg, integral, rev = parsed
            w.boolean(neg)
            w.uint(integral)
            w.uint(rev)
        elif k == "double":
            w.integer(parsed[0])
            w.integer(parsed[1])
        elif k == "integer":
            w.integer(parsed)
        elif k == "unsigned":
            w.uint(parsed)
        elif k == "nbit":
            w.nbit(parsed - rep.lo, rep.n)
        elif k == "datetime":
            write_datetime(w, rep.dt, parsed)
        elif k in ("base64Binary", "hexBinary"):
            w.uint(len(parsed))
            w.octets(parsed)
        elif k == "list":
            w.uint(len(parsed))
            for _lex, p in parsed:
                self.write(w, rep.item, p, key)
        else:
            raise EXIError("cannot write " + k)

    def write_untyped(self, w, s, key):
        self.table.write_value(w, key, s, lambda ww, t: write_literal(ww, STRING, t))

    # -- reading --------------------------------------------------------------------------------
    def read(self, r, rep, key):
        """Reads a value and returns its rendering for the decoded event list."""
        k = rep.kind
        if k == "string":
            return {
                "s": self.table.read_value(
                    r, key, lambda rr, n: read_literal(rr, rep, n)
                )
            }
        if k == "enum":
            i = r.nbit(width(len(rep.values)))
            if i >= len(rep.values):
                raise EXIError("enumeration index out of range")
            return {"e": rep.values[i]}
        if k == "boolean":
            if rep.pattern_bool:
                return {"b": ("false", "0", "true", "1")[r.nbit(2)]}
            return {"b": "true" if r.nbit(1) else "false"}
        if k == "decimal":
            neg = r.boolean()
            integral = r.uint()
            rev = r.uint()
            return {"d": ("-" if neg else "") + str(integral) + "." + str(rev)[::-1]}
        if k == "double":
            mant = r.integer()
            exp = r.integer()
            if exp == FLOAT_SPECIAL:
                return {"f": "INF" if mant == 1 else "-INF" if mant == -1 else "NaN"}
            if not (-FLOAT_EXP_MAX <= exp <= FLOAT_EXP_MAX):
                raise EXIError("float exponent out of range")
            return {"f": f"{mant}E{exp}"}
        if k == "integer":
            return {"i": str(r.integer())}
        if k == "unsigned":
            return {"i": str(r.uint())}
        if k == "nbit":
            v = r.nbit(rep.n) + rep.lo
            if v > rep.hi:
                raise EXIError("bounded integer out of range")
            return {"i": str(v)}
        if k == "datetime":
            return {"t": read_datetime(r, rep.dt)}
        if k in ("base64Binary", "hexBinary"):
            n = r.uint()
            return {"x": r.octets(n).hex()}
        if k == "list":
            n = r.uint()
            return {"l": [self.read(r, rep.item, key) for _ in range(n)]}
        raise EXIError("cannot read " + k)

    def read_untyped(self, r, key):
        return {
            "s": self.table.read_value(
                r, key, lambda rr, n: read_literal(rr, STRING, n)
            )
        }


def _same_value(rep, a, b):
    if rep.kind == "datetime":
        return a == b
    return a == b


def write_literal(w, rep, s):
    if rep.charset is None:
        for ch in s:
            w.uint(ord(ch))
        return
    n = len(rep.charset)
    bits = width(n + 1)
    idx = rep.charset_index
    for ch in s:
        i = idx.get(ch)
        if i is None:
            w.nbit(n, bits)
            w.uint(ord(ch))
        else:
            w.nbit(i, bits)


def read_literal(r, rep, count):
    out = []
    if rep.charset is None:
        for _ in range(count):
            cp = r.uint()
            if cp > 0x10FFFF:
                raise EXIError("code point out of range")
            out.append(chr(cp))
        return "".join(out)
    n = len(rep.charset)
    bits = width(n + 1)
    for _ in range(count):
        i = r.nbit(bits)
        if i < n:
            out.append(rep.charset[i])
        elif i == n:
            cp = r.uint()
            if cp > 0x10FFFF:
                raise EXIError("code point out of range")
            out.append(chr(cp))
        else:
            raise EXIError("restricted character index out of range")
    return "".join(out)


def write_datetime(w, kind, d):
    if kind in ("dateTime", "date", "gYearMonth", "gYear"):
        w.integer(d["year"] - 2000)
    if kind in ("dateTime", "date", "gYearMonth", "gMonthDay", "gDay", "gMonth"):
        w.nbit((d["month"] or 0) * 32 + (d["day"] or 0), 9)
    if kind in ("dateTime", "time"):
        h, mi, se = d["time"]
        w.nbit((h * 64 + mi) * 64 + se, 17)
        frac = d["frac"]
        if frac is not None and int(frac) != 0:
            w.boolean(True)
            w.uint(int(frac[::-1]))
        else:
            w.boolean(False)
    if d["tz"] is not None:
        w.boolean(True)
        w.nbit(d["tz"] + 896, 11)
    else:
        w.boolean(False)


def read_datetime(r, kind):
    year = month = day = None
    out = ""
    if kind in ("dateTime", "date", "gYearMonth", "gYear"):
        year = r.integer() + 2000
    if kind in ("dateTime", "date", "gYearMonth", "gMonthDay", "gDay", "gMonth"):
        md = r.nbit(9)
        month, day = md // 32, md % 32
    tail = ""
    if kind in ("dateTime", "time"):
        t = r.nbit(17)
        h, mi, se = t // 4096, (t // 64) % 64, t % 64
        tail = f"{h:02d}:{mi:02d}:{se:02d}"
        if r.boolean():
            tail += "." + str(r.uint())[::-1]
    tz = ""
    if r.boolean():
        v = r.nbit(11) - 896
        if v == 0:
            tz = "Z"
        else:
            sign = "-" if v < 0 else "+"
            a = abs(v)
            tz = f"{sign}{a // 64:02d}:{a % 64:02d}"
    ys = "" if year is None else (f"-{-year:04d}" if year < 0 else f"{year:04d}")
    if kind == "dateTime":
        out = f"{ys}-{month:02d}-{day:02d}T{tail}"
    elif kind == "time":
        out = tail
    elif kind == "date":
        out = f"{ys}-{month:02d}-{day:02d}"
    elif kind == "gYearMonth":
        out = f"{ys}-{month:02d}"
    elif kind == "gYear":
        out = ys
    elif kind == "gMonthDay":
        out = f"--{month:02d}-{day:02d}"
    elif kind == "gDay":
        out = f"---{day:02d}"
    elif kind == "gMonth":
        out = f"--{month:02d}"
    return out + tz


XSD_NAME = XSD_NS

"""Reads OpenFOAM files (ascii or binary, optionally gzipped) into a tree.

    Dict  ordered (key, value) entries; key None for a bare top-level list
    value list of Word, Str, Num, Seq, Dict, Arr
    Seq   bracketed items: '(' list, '[' dimensions, '{' uniform list
    Arr   a numeric list as a numpy array
Files it cannot read this way (binary records of undeclared type) raise ParseError; the
comparer then requires them to be identical byte for byte.
"""

from __future__ import annotations

import math
import re
import zlib
from dataclasses import dataclass, field

import numpy as np


class Word(str):
    pass


class Str(str):
    pass


@dataclass
class Num:
    value: float
    text: str
    float_field: bool = False

    @property
    def is_int(self) -> bool:
        return re.fullmatch(r"[-+]?\d+", self.text) is not None


@dataclass
class Seq:
    kind: str
    items: list


@dataclass
class Arr:
    data: np.ndarray  # shape (n,) or (n, k)
    is_int: bool  # every element was written as an integer
    texts: (
        np.ndarray | None
    )  # ascii only: rounding allowance per element, NaN for an integer (see unit)


@dataclass
class Dict:
    entries: list = field(default_factory=list)
    has_leading_header: bool = False

    def get(self, key, default=None):
        for k, v in self.entries:
            if k == key:
                return v
        return default

    def keys(self):
        return [k for k, _ in self.entries]


class ParseError(ValueError):
    pass


# Components per element of types written as raw binary.
_NCOMP = {
    "scalar": 1,
    "vector": 3,
    "tensor": 9,
    "symmTensor": 6,
    "sphericalTensor": 1,
    "label": 1,
    "point": 3,
    "vector2D": 2,
    "tensor2D": 4,
    "symmTensor2D": 3,
    "complex": 2,
    "bool": 1,
}
# Element type of the top-level list, by file class.
_CLASS_TYPE = {
    "vectorField": "vector",
    "pointField": "vector",
    "scalarField": "scalar",
    "labelList": "label",
    "labelField": "label",
    "faceCompactList": "label",
    "tensorField": "tensor",
    "symmTensorField": "symmTensor",
    "sphericalTensorField": "sphericalTensor",
    "boolList": "bool",
    "cellZone": "label",
    "faceZone": "label",
    "pointZone": "label",
    "cellSet": "label",
    "faceSet": "label",
    "pointSet": "label",
}

_SPACE = b" \t\r\n\f\v"
_NUM_RE = re.compile(rb"[-+]?(\d+\.?\d*([eE][-+]?\d+)?|\.\d+([eE][-+]?\d+)?)")
_MAX_BLOCK_DEPTH = 2
_GUNZIP_CHUNK_INIT = 512
_GUNZIP_CHUNK_MAX = 65536


class _Reader:
    def __init__(
        self,
        data: bytes,
        *,
        max_tokens: int | None = None,
        _token_budget: list[int] | None = None,
        _depth: int = 0,
    ):
        self.b = data
        self.i = 0
        self.binary = False
        self.label_bytes = 4
        self.scalar_bytes = 8
        self.file_class = None
        self.header = Dict()
        self._depth = _depth
        if _token_budget is not None:
            self._token_budget: list[int] | None = _token_budget
        elif max_tokens is not None:
            self._token_budget = [max_tokens]
        else:
            self._token_budget = None

    # ---- lexing ----
    def skip(self):
        b, n = self.b, len(self.b)
        while self.i < n:
            c = b[self.i]
            if c in _SPACE:
                self.i += 1
            elif b.startswith(b"//", self.i):
                j = b.find(b"\n", self.i)
                self.i = n if j < 0 else j + 1
            elif b.startswith(b"/*", self.i):
                j = b.find(b"*/", self.i + 2)
                if j < 0:
                    raise ParseError("unterminated comment")
                self.i = j + 2
            else:
                return

    def peek(self) -> bytes:
        self.skip()
        return self.b[self.i : self.i + 1]

    def token(self):
        """Next scalar token or punctuation (bytes of length 1)."""
        self.skip()
        b, n = self.b, len(self.b)
        if self.i >= n:
            return None
        if self._token_budget is not None:
            self._token_budget[0] -= 1
            if self._token_budget[0] < 0:
                raise ParseError("file has too many tokens")
        c = b[self.i : self.i + 1]
        if c in (b"(", b")", b"{", b"}", b"[", b"]", b";"):
            self.i += 1
            return c
        if c == b'"':
            j = self.i + 1
            out = bytearray()
            while j < n and b[j : j + 1] != b'"':
                if b[j : j + 1] == b"\\" and j + 1 < n:
                    out += (
                        b[j + 1 : j + 2]
                        if b[j + 1 : j + 2] in (b'"', b"\\")
                        else b[j : j + 2]
                    )
                    j += 2
                else:
                    out += b[j : j + 1]
                    j += 1
            if j >= n:
                raise ParseError("unterminated string")
            self.i = j + 1
            return Str(out.decode("utf-8", "replace"))
        m = _NUM_RE.match(b, self.i)
        if m and (
            m.end() >= n
            or b[m.end()] in _SPACE
            or b[m.end() : m.end() + 1] in (b"(", b")", b"{", b"}", b"[", b"]", b";")
        ):
            self.i = m.end()
            t = m.group().decode()
            return Num(float(t), t)
        # word: up to a delimiter; parentheses inside a word are kept while balanced
        j, depth = self.i, 0
        while j < n:
            ch = b[j : j + 1]
            if ch in (
                b" ",
                b"\t",
                b"\r",
                b"\n",
                b"\f",
                b"\v",
                b";",
                b"{",
                b"}",
                b"[",
                b"]",
                b'"',
            ):
                break
            if ch == b"(":
                if j == self.i:
                    break
                depth += 1
            elif ch == b")":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        if j == self.i:
            raise ParseError(f"unexpected byte {b[self.i : self.i + 1]!r} at {self.i}")
        w = b[self.i : j]
        if any(c < 32 or c > 126 for c in w):
            raise ParseError(f"binary data where text was expected at {self.i}")
        self.i = j
        return Word(w.decode())

    # ---- structure ----
    def _brace_looks_like_dict(self) -> bool:
        """Assuming next token is '{', return True if the braced body looks like a dictionary
        rather than a uniform list N{value}."""
        saved = self.i
        saved_budget = self._token_budget[0] if self._token_budget is not None else None
        try:
            if self.token() != b"{":
                return False
            c = self.peek()
            if c == b"}":
                return True  # empty dictionary {}
            while True:
                c = self.peek()
                if c == b"":
                    return False
                if c == b"{":
                    return True
                if c == b"}":
                    return False
                if c == b";":
                    return True
                t = self.token()
                if t is None:
                    return False
        except ParseError:
            return False
        finally:
            self.i = saved
            if self._token_budget is not None and saved_budget is not None:
                self._token_budget[0] = saved_budget

    def _starts_bare_list(self) -> bool:
        """True if the next top-level construct is a bare list (e.g. (...), N(...), N{val})
        rather than a dictionary entry (including numerically-keyed dicts like cellTable)."""
        c = self.peek()
        if c == b"(":
            return True
        if self.file_class in {"dictionary", "IOdictionary"}:
            return False
        if not _NUM_RE.match(self.b, self.i):
            return False
        saved = self.i
        saved_budget = self._token_budget[0] if self._token_budget is not None else None
        try:
            tok = self.token()
            if not isinstance(tok, Num):
                return False
            nxt = self.peek()
            if nxt == b"(":
                return True
            if nxt == b"{":
                if _class_type(self.file_class) is not None:
                    return True
                return not self._brace_looks_like_dict()
            return nxt in (b"", b";")
        finally:
            self.i = saved
            if self._token_budget is not None and saved_budget is not None:
                self._token_budget[0] = saved_budget

    def parse_file(self) -> Dict:
        top = Dict()
        while True:
            self.skip()
            if self.i >= len(self.b):
                return top
            if self._starts_bare_list():
                # bare top-level list (mesh files, sets, zones)
                top.entries.append((None, self.value_until_end()))
                continue
            key = self.token()
            if isinstance(key, bytes):
                raise ParseError(f"unexpected {key!r} at top level")
            if isinstance(key, Num):
                key = Word(key.text)
            is_first = not top.entries
            val = self.entry_value(key)
            top.entries.append((key, val))
            if (
                is_first
                and isinstance(key, Word)
                and key == "FoamFile"
                and val
                and isinstance(val[0], Dict)
            ):
                top.has_leading_header = True
                self.read_header(val)
                if self.file_class == "decomposedBlockData":
                    top.entries.append((None, self.blocks()))
                    return top

    def blocks(self) -> list:
        """Collated file: one sized block per processor. Blocks without their own header take
        the format and class of the file's data.format and data.class."""
        if self._depth >= _MAX_BLOCK_DEPTH:
            raise ParseError("nested decomposedBlockData too deep")
        out = []
        hdr = self.header
        ctx = {
            "binary": str((hdr.get(Word("data.format")) or ["ascii"])[0]) == "binary",
            "file_class": str((hdr.get(Word("data.class")) or [None])[0]),
            "label_bytes": self.label_bytes,
            "scalar_bytes": self.scalar_bytes,
        }
        while True:
            self.skip()
            if self.i >= len(self.b):
                return out
            n = self.token()
            if not isinstance(n, Num) or not n.is_int or self.peek() != b"(":
                raise ParseError("malformed collated block")
            self.i += 1
            if len(n.text.lstrip("+-")) > 18:
                raise ParseError("collated block size out of range")
            size = int(n.text)
            if size < 0:
                raise ParseError(f"negative collated block size: {size}")
            raw = self.b[self.i : self.i + size]
            if len(raw) != size or self.b[self.i + size : self.i + size + 1] != b")":
                raise ParseError("collated block truncated")
            self.i += size + 1
            out.append(
                parse(
                    raw,
                    ctx,
                    decompress=False,
                    _token_budget=self._token_budget,
                    _depth=self._depth + 1,
                )
            )

    def read_header(self, value):
        d = value[0] if value and isinstance(value[0], Dict) else None
        if d is None:
            return
        self.header = d
        fmt = d.get(Word("format"))
        self.binary = bool(fmt) and str(fmt[0]) == "binary"
        cls = d.get(Word("class"))
        self.file_class = str(cls[0]) if cls else None
        arch = d.get(Word("arch"))
        if arch:
            m = re.search(r"label=(\d+)", str(arch[0]))
            if m:
                if m.group(1) not in ("32", "64"):
                    raise ParseError(f"unsupported binary label width: {m.group(1)}")
                self.label_bytes = int(m.group(1)) // 8
            m = re.search(r"scalar=(\d+)", str(arch[0]))
            if m:
                if m.group(1) not in ("32", "64"):
                    raise ParseError(f"unsupported binary scalar width: {m.group(1)}")
                self.scalar_bytes = int(m.group(1)) // 8

    def entry_value(self, key: Word | Str | Num) -> list:
        """Read a dictionary value, including the declared type of a uniform field.

        Args:
            key: The dictionary key preceding the value.

        Returns:
            Parsed items up to the terminating semicolon, or one subdictionary.
        """
        if self.peek() == b"{":
            self.token()
            body = self.dict_body()
            if self.peek() == b";":
                self.token()
            return [body]
        if isinstance(key, Word) and key.startswith("#"):
            t = self.token()  # directive: one argument, no ';'
            return [t]
        items = []
        hint = None
        while True:
            if self.peek() == b";":
                self.token()
                return items
            if self.peek() == b"}" or self.peek() == b"":
                raise ParseError(f"entry {key!r} not terminated by ';'")
            item = self.item(hint, items)
            if isinstance(item, Word) and item.startswith("List<"):
                hint = item[5:-1]
            elif item == "uniform":
                field = re.search(
                    r"(Scalar|Vector|SphericalTensor|SymmTensor|Tensor)Field$",
                    self.file_class or "",
                    re.IGNORECASE,
                )
                if field:
                    hint = field.group(1).lower()
                    if hint.endswith("tensor") and hint != "tensor":
                        hint = hint[:-6] + "Tensor"
            items.append(item)

    def value_until_end(self) -> list:
        items = []
        while self.peek() not in (b"",):
            if self.peek() == b";":
                self.token()
                continue
            items.append(self.item(_class_type(self.file_class), items))
        return items

    def dict_body(self) -> Dict:
        d = Dict()
        while True:
            c = self.peek()
            if c == b"}":
                self.token()
                return d
            if c == b"":
                raise ParseError("unterminated dictionary")
            key = self.token()
            if isinstance(key, bytes):
                raise ParseError(f"unexpected {key!r} in dictionary")
            if isinstance(key, Num):
                key = Word(key.text)
            d.entries.append((key, self.entry_value(key)))

    def item(self, hint: str | None, prev: list, *, element: bool = False) -> object:
        """Read one value. The declared element type distinguishes field zeros from counts.

        Args:
            hint: OpenFOAM list or field element type, if declared.
            prev: Tokens already consumed at this nesting level.
            element: Whether the value occurs inside the declared list.

        Returns:
            A parsed token, dictionary or sequence.
        """
        c = self.peek()
        if c == b"(":
            n = (
                prev[-1]
                if prev and isinstance(prev[-1], Num) and prev[-1].is_int
                else None
            )
            if self.binary and n is not None:
                if len(n.text.lstrip("+-")) > 18:
                    raise ParseError("binary list length out of range")
                a = self.binary_list(int(n.text), hint)
                if a is not None:
                    return a
            self.token()
            return self.seq_body(")", "(", hint)
        if c == b"[":
            self.token()
            return self.seq_body("]", "[")
        if c == b"{":
            self.token()
            if prev and isinstance(prev[-1], Num):
                return self.seq_body("}", "{", hint)  # uniform list N{value}
            return self.dict_body()
        t = self.token()
        if isinstance(t, bytes):
            raise ParseError(f"unexpected {t!r} at {self.i}")
        if isinstance(t, Num) and (element or (prev and prev[-1] == "uniform")):
            t.float_field = hint in _NCOMP and hint not in {"label", "bool"}
        return t

    def seq_body(self, close: str, kind: str, hint: str | None = None) -> Arr | Seq:
        """Read a delimited sequence, retaining declared types for numeric elements.

        Args:
            close: Closing delimiter.
            kind: Opening delimiter used in the syntax tree.
            hint: Declared type inherited by nested vector components.

        Returns:
            A numeric array or a heterogeneous sequence.
        """
        items = []
        while True:
            c = self.peek()
            if c == close.encode():
                self.token()
                return _as_array(kind, items)
            if c == b"":
                raise ParseError(f"unterminated '{kind}'")
            if c == b"{" and items and isinstance(items[-1], (Word, Str)):
                self.token()
                items.append(
                    self.dict_body()
                )  # named dictionary inside a list (boundary)
                continue
            items.append(self.item(hint, items, element=True))

    def _dtype(self, typ):
        if typ == "label":
            if self.label_bytes not in (4, 8):
                raise ParseError(
                    f"unsupported binary label width: {self.label_bytes * 8}"
                )
            return np.dtype(f"<i{self.label_bytes}")
        if typ == "bool":
            return np.dtype("u1")
        if self.scalar_bytes not in (4, 8):
            raise ParseError(
                f"unsupported binary scalar width: {self.scalar_bytes * 8}"
            )
        return np.dtype(f"<f{self.scalar_bytes}")

    def binary_list(self, n: int, typ):
        """N values of a declared type as raw bytes, or None if the list is untyped
        (e.g. a list of dictionaries in a binary file)."""
        if typ not in _NCOMP:
            return None
        if n < 0:
            raise ParseError(f"negative binary list length: {n}")
        self.skip()
        start = self.i + 1
        dt, k = self._dtype(typ), _NCOMP[typ]
        end = start + n * k * dt.itemsize
        if end < start or end >= len(self.b) or self.b[end : end + 1] != b")":
            raise ParseError(
                f"invalid binary {typ} list payload of length {n} at {self.i}"
            )
        self.i = end + 1
        a = np.frombuffer(self.b[start:end], dtype=dt).astype(
            np.int64 if dt.kind in "iu" else np.float64
        )
        return Arr(a.reshape(n, k) if k > 1 else a, dt.kind in "iu", None)


def _class_type(cls):
    """Element type of a file's top-level list, e.g. labelList, vectorIOField -> label, vector."""
    if cls in _CLASS_TYPE:
        return _CLASS_TYPE[cls]
    m = re.fullmatch(r"(\w+?)(?:IO)?(?:List|Field)", cls or "")
    return m.group(1) if m and m.group(1) in _NCOMP else None


def _decimals(t: str) -> int:
    """Digits after the point in a written number, counting the exponent (1.5e-3 -> 4)."""
    m = re.fullmatch(r"[-+]?(\d*)\.?(\d*)(?:[eE]([-+]?\d+))?", t)
    if not m:
        return 0
    return len(m.group(2)) - int(m.group(3) or 0)


FLOAT_ZERO = 1e-15
_EXACT_FLOAT_INT = 1 << 53


def unit(t: str, float_field: bool = False) -> float:
    """Calculate the rounding allowance from a reference token.

    Args:
        t: Number as printed by OpenFOAM.
        float_field: Whether the file declares a floating-point field element.

    Returns:
        Absolute rounding unit, or NaN for an exact integer token.
    """
    value = abs(float(t))
    if re.fullmatch(r"[-+]?\d+", t):
        return FLOAT_ZERO if (value == 0 and float_field) else math.nan
    if re.fullmatch(r"[-+]?\d+\.", t):
        if value == 0:
            return FLOAT_ZERO
        if value < 1e6:
            return 10.0 ** (math.floor(math.log10(value)) - 5)
        return math.nan
    if not math.isfinite(value):
        return math.nan
    exponent = -_decimals(t)
    if "e" in t.lower() and value > 0:
        exponent = min(exponent, math.floor(math.log10(value)) - 5)
    if exponent > 308:
        return math.nan
    return max(10.0**exponent, FLOAT_ZERO) if value == 0 else 10.0**exponent


def _as_array(kind: str, items: list) -> Arr | Seq:
    """Pack homogeneous numeric sequences and keep integer labels lossless.

    Args:
        kind: Opening delimiter.
        items: Child nodes in source order.

    Returns:
        An array with expected precision per element or the original sequence.
    """
    if kind == "(" and items:
        if all(isinstance(x, Num) for x in items):
            integral = all(x.is_int for x in items)
            if integral:
                data = np.array([int(x.text) for x in items])
            elif any(x.is_int and abs(x.value) >= _EXACT_FLOAT_INT for x in items):
                data = np.array(
                    [int(x.text) if x.is_int else x.value for x in items],
                    dtype=object,
                )
            else:
                data = np.array([x.value for x in items])
            return Arr(
                data,
                integral and not any(x.float_field for x in items),
                np.array([unit(x.text, x.float_field) for x in items]),
            )
        if all(isinstance(x, Arr) and x.data.ndim == 1 for x in items):
            k = len(items[0].data)
            if k and all(len(x.data) == k for x in items):
                has_float = any(x.data.dtype.kind == "f" for x in items)
                has_large_int = any(
                    x.data.dtype.kind in "iu"
                    and bool(
                        np.any(
                            (x.data >= _EXACT_FLOAT_INT) | (x.data <= -_EXACT_FLOAT_INT)
                        )
                    )
                    for x in items
                )
                arrays = (
                    [x.data.astype(object) for x in items]
                    if has_float and has_large_int
                    else [x.data for x in items]
                )
                return Arr(
                    np.stack(arrays),
                    all(x.is_int for x in items),
                    np.stack([x.texts for x in items]),
                )
    return Seq(kind, items)


MAX_GUNZIPPED = 4 << 30


def _gunzip(data: bytes, *, max_bytes: int | None = None) -> bytes:
    """Decode one or more concatenated RFC 1952 gzip members in O(N) time for the FOAM reader.

    Args:
        data: Encoded bytes.
        max_bytes: Optional tighter cap than MAX_GUNZIPPED.
    Returns:
        Uncompressed content within the configured size limit.
    Raises:
        ParseError: The stream is invalid, truncated, or exceeds the size limit.
    """
    if not data:
        raise ParseError("truncated gzip data")
    limit = MAX_GUNZIPPED if max_bytes is None else min(MAX_GUNZIPPED, max_bytes)
    mv = memoryview(data)
    n = len(data)
    pos = 0
    parts: list[bytes] = []
    total = 0
    while pos < n:
        z = zlib.decompressobj(zlib.MAX_WBITS | 16)
        step = _GUNZIP_CHUNK_INIT
        try:
            while not z.eof:
                if pos >= n:
                    raise ParseError("truncated gzip data")
                chunk_in = mv[pos : pos + step]
                pos += len(chunk_in)
                if step < _GUNZIP_CHUNK_MAX:
                    step = min(_GUNZIP_CHUNK_MAX, step * 2)
                remaining = limit - total
                # Pass remaining + 1 (always >= 1) because max_length=0 is unlimited in zlib.
                out = z.decompress(chunk_in, remaining + 1)
                if out:
                    total += len(out)
                    parts.append(out)
                if total > limit or z.unconsumed_tail:
                    raise ParseError("compressed content too large")
            tail = z.flush()
        except zlib.error as exc:
            raise ParseError("invalid gzip data") from exc
        if tail:
            total += len(tail)
            parts.append(tail)
        if total > limit:
            raise ParseError("compressed content too large")
        if not z.eof:
            raise ParseError("truncated gzip data")
        pos -= len(z.unused_data)
    return b"".join(parts)


def parse(
    data: bytes,
    context: dict | None = None,
    *,
    decompress: bool = True,
    max_bytes: int | None = None,
    max_tokens: int | None = None,
    _token_budget: list[int] | None = None,
    _depth: int = 0,
) -> Dict:
    if decompress and data[:2] == b"\x1f\x8b":
        data = _gunzip(data, max_bytes=max_bytes)
    r = _Reader(data, max_tokens=max_tokens, _token_budget=_token_budget, _depth=_depth)
    for k, v in (context or {}).items():
        setattr(r, k, v)
    return r.parse_file()


def read(path) -> Dict:
    with open(path, "rb") as f:
        return parse(f.read())

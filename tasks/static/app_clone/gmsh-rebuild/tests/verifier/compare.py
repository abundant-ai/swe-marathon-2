"""Output comparison for gmsh-rebuild: masking rules and the per-file match test.

A case's outputs are its exit code, its terminal output (`<log>`) and every file it created or
changed in its working folder. Two outputs match when:

- text (meshes, scripts, logs, SVG/EPS/...): equal after masking run times, dates, rates, memory
  figures, temporary paths, build details and the path of gmsh.py; or the same once numbers are
  ignored, with every number within a relative 1e-6 (absolute 1e-12 near zero);
- images (PNG, JPEG, GIF, PPM, ...): same size (and frame count for multi-frame GIFs), and at most
  0.1 % of pixels per frame differ by more than 2 % of the colour range (ImageMagick `compare
  -fuzz 2% -metric AE`); whole-screen GUI screenshots (shot_*.png) have only the main window's
  status-bar message text region (the wall/CPU times, leaving status buttons unmasked) blanked;
- raw YUV images (.yuv): same length, at most 0.1 % of samples differ by more than 2 % of range;
- PDF: rendered by Ghostscript (72 dpi), the same number of pages, each page as an image;
- .svgz/.epsz: decompressed, then as text;
- CGNS/MED (HDF5): `h5dump` text dumps compared as text;
- binary files (meshes written with -bin) are never masked as text. Binary MSH, STL and legacy
  VTK files are read in lockstep: every integer and every other byte equal, the reals (MSH node
  coordinates and entity bounding boxes, STL facets, VTK points) within the numeric tolerance;
  other binary files must be byte-equal;
- anything else: equal bytes.
Images, PDFs and HDF5 files are parsed by those tools as an unprivileged user on private copies.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_MEM_VAL = re.compile(
    rb"\b0x[0-9a-fA-F]+\b|(?:\b\d+(?:\.\d*)?|(?<![0-9.])\.\d+)(?:[eE][-+]?\d+)?\s*(?:[KMGT]i?[Bb]|bytes)\b"
)
_MEM_HEAD = re.compile(
    rb"^(\s*(?:usage\s*)?(?:[:=]\s*)?)[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", re.I
)
_STEP_STR = rb"(?:'(?:''|[^'])*'|\$)"
_PROG_LINE = re.compile(rb"(Running '|Usage:[ \t]+)([^\r\n']*)")
_PROG_TOK = re.compile(rb"[^ \t]+")
_GMSH_BASENAME = re.compile(rb"gmsh(?:[-_][\w.+-]+)?")
_FILE_ARG_EXT = re.compile(rb"[A-Za-z][A-Za-z0-9_+-]*")
_EXE_EXT = frozenset({b"bin", b"exe", b"sh", b"elf"})


def _mask_memory_line(m: re.Match) -> bytes:
    rest = _MEM_VAL.sub(b"N", m.group(2))
    rest = _MEM_HEAD.sub(rb"\1N", rest)
    return m.group(1) + rest


def _is_cli_arg_token(tok: bytes) -> bool:
    if (
        tok[:1] in (b"-", b"/", b"[", b"<", b'"', b"(")
        or tok in (b".", b"..")
        or tok.startswith((b"./", b"../"))
        or tok.endswith(b"/")
    ):
        return True
    base = tok.rsplit(b"/", 1)[-1]
    dot = base.rfind(b".")
    if dot > 0:
        ext = base[dot + 1 :]
        if _FILE_ARG_EXT.fullmatch(ext) and ext.lower() not in _EXE_EXT:
            return True
    return False


def _mask_program_path(m: re.Match) -> bytes:
    prefix, rest = m.group(1), m.group(2)
    for fixed in (b"/usr/local/bin/gmsh", b"gmsh"):
        n = len(fixed)
        if rest.startswith(fixed) and (
            len(rest) == n or rest[n : n + 1] in (b" ", b"\t")
        ):
            return prefix + b"GMSH_PREFIX/gmsh" + rest[n:]
    if not rest.startswith(b"/app/rebuild/"):
        return m.group(0)
    tail = rest[len(b"/app/rebuild/") :]
    if not tail or tail[:1] in (b" ", b"\t"):
        return m.group(0)
    it = _PROG_TOK.finditer(tail)
    first = next(it)
    exe_end = first.end()
    tok0 = first.group(0)
    have_gmsh = b"/" in tok0 and bool(
        _GMSH_BASENAME.fullmatch(tok0.rsplit(b"/", 1)[-1])
    )
    for tm in it:
        tok = tm.group(0)
        if _is_cli_arg_token(tok):
            break
        if b"/" in tok:
            base = tok.rsplit(b"/", 1)[-1]
            is_gmsh = bool(_GMSH_BASENAME.fullmatch(base))
            if have_gmsh and not is_gmsh:
                break
            exe_end = tm.end()
            have_gmsh = is_gmsh
    return prefix + b"GMSH_PREFIX/gmsh" + tail[exe_end:]


_DQUOTE = re.compile(rb'"(?:\\[^\r\n]|[^"\\\r\n])*"')

# Generic timing/memory/date/header masks applied ONLY outside double-quoted strings so
# user-visible quoted physical names or labels like "1s", "2s", "Memory 12 MB", "CreationDate"
# are never rewritten to match different strings.
_UNQUOTED_MASKS = [
    (re.compile(rb"\((Wall|CPU)[^)]*\)"), b"(TIME)"),
    (re.compile(rb"\b\d+(\.\d+)?(e[-+]?\d+)? ?s(econds)?\b"), b"Ns"),
    # memory figures change from run to run: mask memory sizes, addresses and leading memory
    # numbers without clobbering unrelated trailing counts or words
    (re.compile(rb"([Mm]emory)([^\n]*)"), _mask_memory_line),
    (re.compile(rb"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}\b"), b"DATE"),
    (re.compile(rb"\b\d+(?:\.\d*)?(?:e[-+]?\d+)? sec\.?"), b"N sec"),             # "created in 0.03 sec."
    (re.compile(rb"\(\d+(\.\d+)? [A-Za-z]+/s\)"), b"(RATE)"),           # "(379384 tets/s)"
    (re.compile(rb"CreationDate[^\n]*"), b"CreationDate MASKED"),        # SVG, PDF, EPS/PS headers
    (re.compile(rb"(Build date|Build host|Packager|Packaged by|Build options)\s*:[^\n]*"), rb"\1 : MASKED"),
]

# Anchored banners, STEP headers, explicit key-value options, and path rules that intentionally
# operate across quotes or whole lines.
_GLOBAL_MASKS = [
    (
        re.compile(
            rb"(^Info\s*:\s*(?:Started|Stopped) on )"
            rb"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}"
            rb"(?: \(From start: [^)\r\n]*\))?[ \t]*\r?$",
            re.M,
        ),
        rb"\1DATE",
    ),
    (
        re.compile(
            rb'^([ \t]*"date"\s*:\s*")'
            rb"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}"
            rb'(")',
            re.M,
        ),
        rb"\1DATE\2",
    ),
    (re.compile(rb"/(?:private/var/folders/[^/]+/[^/]+/T|tmp)/tmp[._]?\w+"), b"/tmp/X"),
    # STEP FILE_NAME: normalize only argument 1 (file path/name) and argument 2 (timestamp),
    # preserving author, organization, preprocessor version, originating system and authorization
    (re.compile(rb"(FILE_NAME\s*\(\s*)" + _STEP_STR + rb"(\s*,\s*)" + _STEP_STR + rb"(\s*,.*?\)\s*;)", re.S),
     rb"\1'PATH'\2'DATE'\3"),
    (
        re.compile(
            rb"(^Info\s*:\s*t(?:EmptyMesh|VerifyBnd|BndRecovery|ConvertMesh|Refine|Optimize|Init|Tet|Delaunay|Color|Opt)\s*=\s*)"
            rb"\d+(?:\.\d+)?(?:[eE][-+]?\d+)?",
            re.M,
        ),
        rb"\1TIME",
    ),  # HXT phase timings
    (re.compile(rb"(General\.Build(?:Options|Info)\s*=\s*)(['\"])[^'\"\n]*\2"), rb"\1\2MASKED\2"),
    (re.compile(rb"(Mesh\.CpuTime\s*=\s*)[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"), rb"\1TIME"),
    (re.compile(rb"\"?/(?:opt/gold/lib|app/rebuild/lib|tmp/gmsh-api-\w+)/gmsh\.py\"?"), b"GMSH_PY"),  # tracebacks
    # General.ExecutableFileName is the path of whatever runs the code (the program, or the Python
    # that loaded the library): any value, in an option file or printed by a script
    (re.compile(rb"(ExecutableFileName = )(['\"])[^'\"\n]*\2"), rb"\1\2GMSH_EXE\2"),
    # a file of the case's working folder may be named in full or relative to it (including './file')
    (re.compile(rb"/work/[\w.+-]+/"), b""),
    (re.compile(rb"(?<=['\"\s(])\./(?=[\w.+-])"), b""),
    (re.compile(rb"/tmp/case-homes/[\w.+-]+/"), b"/tmp/case-homes/CASE/"),
    (re.compile(rb"/tmp/gmsh-probes/[\w.+-]+/"), b"/tmp/gmsh-probes/CASE/"),
    # paths of the program under test; the submission may keep its executable anywhere in its tree
    # (bin/gmsh may be a link or a launcher) and print that path where Gmsh prints its own: under
    # any name where Gmsh prints the program it was started as, or bare 'gmsh', under gmsh elsewhere
    (_PROG_LINE, _mask_program_path),
    (re.compile(rb"/app/rebuild(?:/[\w.+-]+)+/gmsh(?![\w.-])"), b"GMSH_PREFIX/gmsh"),
    (re.compile(rb"/usr/local/bin/gmsh(?![\w.-])"), b"GMSH_PREFIX/gmsh"),
    (re.compile(rb"/(?:opt/gold|app/rebuild)/(?:bin|lib)\b"), b"GMSH_PREFIX"),
]

MASKS = [*_GLOBAL_MASKS, *_UNQUOTED_MASKS]
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ppm", ".pnm", ".pgm", ".bmp", ".tga"}
TEXT_EXT = {".eps", ".ps", ".pgf", ".geo", ".msh", ".pos", ".geo_unrolled", ".opt", ".vtk", ".stl", ".unv",
            ".inp", ".mesh", ".bdf", ".p3d", ".wrl", ".ply2", ".obj", ".off", ".dat", ".txt", ".csv", ".x3d",
            ".svg", ".tex", ".stp", ".step", ".igs", ".iges", ".log", ".json", ".py", ".m", ".su2", ".key",
            ".neu", ".diff", ".ir3", ".brep", ".xao", ".rad", ".celum", ".tochnog", ".ply", ".off"}
NUM = re.compile(rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+|[dD][+-]\d+)?")
QUOTE = re.compile(rb'"(?:\\[^\r\n]|[^"\\\r\n])*"|(?<![A-Za-z0-9_])\'(?:\\[^\r\n]|[^\'\\\r\n])*\'')
WHOLE = re.compile(rb"[-+]?\d+")
MAX_NUM_TOKEN_LEN = 1024
REL_TOL, ABS_TOL = 1e-6, 1e-12
PIXEL_SHARE, FUZZ = 0.001, "2%"
NUMERIC_MAX = 64 * 2**20       # larger text files must match after masking (no number-by-number pass)
# Only the status-bar message text region inside the default 800x650 main window at (50,50),
# keeping all status-bar buttons (x=50..255) and adjacent dialogs (x>850) unmasked
STATUS_BAR = "rectangle 260,674 850,698"


def _apply_masks(b: bytes, rules: list) -> bytes:
    for rx, rep in rules:
        b = rx.sub(rep, b)
    return b


def mask(b: bytes) -> bytes:
    b = _apply_masks(b, _GLOBAL_MASKS)
    if b'"' not in b:
        return _apply_masks(b, _UNQUOTED_MASKS)
    parts: list[bytes] = []
    pos = 0
    for qm in _DQUOTE.finditer(b):
        if qm.start() > pos:
            parts.append(_apply_masks(b[pos:qm.start()], _UNQUOTED_MASKS))
        parts.append(qm.group(0))
        pos = qm.end()
    if pos < len(b):
        parts.append(_apply_masks(b[pos:], _UNQUOTED_MASKS))
    return b"".join(parts)


BINARY = re.compile(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]")   # control bytes text never has (ESC allowed)


class _Differ(Exception):
    pass


class _Pair:
    """Reads two binary files in lockstep. Integers must be equal (so both files keep the same
    layout); floats must agree within the numeric tolerance."""

    def __init__(self, a: bytes, b: bytes, pos: int, order: str = "<", size_t: int = 8):
        self.a, self.b, self.pos, self.o, self.zt = a, b, pos, order, {4: "I", 8: "Q"}[size_t]

    def _take(self, n: int) -> tuple[bytes, bytes]:
        if n < 0 or self.pos + n > len(self.a) or self.pos + n > len(self.b):
            raise _Differ("truncated")
        x, y = self.a[self.pos:self.pos + n], self.b[self.pos:self.pos + n]
        self.pos += n
        return x, y

    def ints(self, n: int, fmt: str = "i") -> list[int]:
        import struct
        x, y = self._take(n * struct.calcsize(fmt))
        if x != y:
            raise _Differ("integers differ")
        return list(struct.unpack(f"{self.o}{n}{fmt}", x))

    def size(self, n: int = 1) -> list[int]:
        return self.ints(n, self.zt)

    def reals(self, n: int, fmt: str = "d") -> None:
        import math, struct
        x, y = self._take(n * struct.calcsize(fmt))
        if x == y:
            return
        for u, v in zip(struct.unpack(f"{self.o}{n}{fmt}", x), struct.unpack(f"{self.o}{n}{fmt}", y)):
            if u != v and not (math.isfinite(u) and math.isfinite(v)
                               and abs(u - v) <= max(ABS_TOL, REL_TOL * max(abs(u), abs(v)))):
                raise _Differ("reals differ")

    def line(self) -> bytes:
        k = self.a.find(b"\n", self.pos)
        if k < 0:
            raise _Differ("no line")
        x, _ = self._take(k + 1 - self.pos)
        if x != self.b[self.pos - len(x):self.pos]:
            raise _Differ("text differs")
        return x

    def same(self, n: int) -> None:
        x, y = self._take(n)
        if x != y:
            raise _Differ("bytes differ")


def _msh_nodes_2(r: _Pair, ver: float) -> None:
    for _ in range(int(r.line())):
        r.ints(1); r.reals(3)
        if ver >= 3 and r.ints(1)[0]:               # MSH3: entity tag, then its dimension and parameters
            dim = r.ints(1)[0]
            if dim == 3:
                r.ints(3)                           # volume nodes: three zero words
            else:
                r.reals(dim)


def _msh_parametric_2(r: _Pair, ver: float) -> None:
    for _ in range(int(r.line())):
        r.ints(1); r.reals(3)
        dim, _entity = r.ints(2)
        r.reals(dim if dim < 3 else 0)              # volume nodes carry no parameters


def _msh_entities_4(r: _Pair, ver: float) -> None:
    counts = r.size(4)
    for dim, n in enumerate(counts):
        for _ in range(n):
            r.ints(1)
            r.reals(3 if dim == 0 and ver >= 4.1 else 6)
            r.ints(r.size()[0])                     # physical tags
            if dim > 0:
                r.ints(r.size()[0])                 # bounding entities


def _msh_partitioned_4(r: _Pair, ver: float) -> None:
    r.size()                                        # number of partitions
    r.ints(2 * r.size()[0])                         # ghost entities (tag, partition)
    counts = r.size(4)
    for dim, n in enumerate(counts):
        for _ in range(n):
            r.ints(3)                               # tag, parent dim, parent tag
            r.ints(r.size()[0])                     # partitions
            r.reals(3 if dim == 0 and ver >= 4.1 else 6)
            r.ints(r.size()[0])
            if dim > 0:
                r.ints(r.size()[0])


def _msh_nodes_4(r: _Pair, ver: float) -> None:
    if ver >= 4.1:
        blocks = r.size(4)[0]
        for _ in range(blocks):
            dim, _tag, param = r.ints(3)
            n = r.size()[0]
            r.size(n)
            r.reals(n * (3 + (dim if param else 0)))
    else:
        blocks = r.size(2)[0]
        for _ in range(blocks):
            _tag, dim, param = r.ints(3)
            n = r.size()[0]
            for _ in range(n):
                r.ints(1); r.reals(3 + (dim if param else 0))


def msh_close(a: bytes, b: bytes) -> bool:
    """Binary MSH (2.x to 4.1): every section byte-equal except node coordinates and entity
    bounding boxes, read in lockstep (the integers equal, the reals within tolerance)."""
    m = re.match(rb"\$MeshFormat\n(\d+(?:\.\d+)?) 1 (\d+)\n", a)
    if not m or len(a) != len(b):
        return False
    ver, zs = float(m[1]), int(m[2])
    parsers = {b"Nodes": _msh_nodes_4 if ver >= 4 else _msh_nodes_2, b"ParametricNodes": _msh_parametric_2}
    if ver >= 4:
        parsers.update({b"Entities": _msh_entities_4, b"PartitionedEntities": _msh_partitioned_4})
    head = re.compile(rb"\$(\w+)\n")
    try:
        r = _Pair(a, b, 0, "<", zs if zs in (4, 8) else 8)
        while r.pos < len(a):
            h = head.match(a, r.pos)
            if not h:
                return False
            r.same(h.end() - r.pos)
            name = h[1]
            end = b"$End" + name + b"\n"
            if name in parsers:
                parsers[name](r, ver)
                if a[r.pos:r.pos + 1] == b"\n":
                    r.same(1)
                if not a.startswith(end, r.pos):    # the section was not read as laid out
                    return False
            k = a.find(end, r.pos)
            if k < 0:
                return False
            r.same(k + len(end) - r.pos)
        return True
    except _Differ:
        return False


def stl_close(a: bytes, b: bytes) -> bool:
    """Binary STL (one or more solids): headers, counts and attributes equal, facets within tolerance."""
    if len(a) != len(b):
        return False
    try:
        r = _Pair(a, b, 0, "<")
        while r.pos < len(a):
            r.same(80)
            for _ in range(r.ints(1, "I")[0]):
                r.reals(12, "f"); r.same(2)
        return True
    except _Differ:
        return False


def vtk_close(a: bytes, b: bytes) -> bool:
    """Legacy binary VTK (big-endian): the POINTS block within tolerance, everything else equal."""
    m = re.search(rb"\nPOINTS (\d+) (double|float)\n", a)
    if not m or len(a) != len(b) or a[:m.end()] != b[:m.end()]:
        return False
    try:
        r = _Pair(a, b, m.end(), ">")
        r.reals(3 * int(m[1]), "d" if m[2] == b"double" else "f")
        r.same(len(a) - r.pos)
        return True
    except _Differ:
        return False


_ONELAB_DB_HDR = re.compile(
    rb"^ONELAB database created by [^\r\n]* on "
    rb"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}\r?\n"
)
_ONELAB_DB_REC_LEN = re.compile(rb"(\d+) ")
_ONELAB_PATH_MASKS = [
    (re.compile(rb"/work/[\w.+-]+/"), b""),
    (re.compile(rb"/tmp/case-homes/[\w.+-]+/"), b"/tmp/case-homes/CASE/"),
    (re.compile(rb"/tmp/gmsh-probes/[\w.+-]+/"), b"/tmp/gmsh-probes/CASE/"),
    (re.compile(rb"/(?:private/var/folders/[^/]+/[^/]+/T|tmp)/tmp[._]?\w+"), b"/tmp/X"),
    (re.compile(rb"/(?:opt/gold|app/rebuild)/(?:bin|lib)\b"), b"GMSH_PREFIX"),
]


def _parse_onelab_db(data: bytes) -> list[list[bytes]] | None:
    """Parse native Gmsh ONELAB length-prefixed `.db` records (onelab::parameter::toFile).
    Validates each record's declared byte length, normalizes only the trial working-directory /
    temp path prefixes inside payloads (never arbitrary strings), and returns per-record NUL fields."""
    pos = 0
    m_hdr = _ONELAB_DB_HDR.match(data)
    if m_hdr:
        pos = m_hdr.end()
    recs: list[list[bytes]] = []
    n = len(data)
    while pos < n:
        if data[pos:pos + 1] in (b"\r", b"\n"):
            pos += 1
            continue
        m_len = _ONELAB_DB_REC_LEN.match(data, pos)
        if not m_len:
            return None
        rlen = int(m_len.group(1))
        pos = m_len.end()
        if rlen < 0 or pos + rlen > n:
            return None
        payload = data[pos:pos + rlen]
        pos += rlen
        if pos < n:
            if data[pos:pos + 2] == b"\r\n":
                pos += 2
            elif data[pos:pos + 1] == b"\n":
                pos += 1
            else:
                return None
        for rx, rep in _ONELAB_PATH_MASKS:
            payload = rx.sub(rep, payload)
        recs.append(payload.split(b"\x00"))
    return recs if recs else None


def onelab_db_close(a: bytes, b: bytes) -> bool:
    """Native ONELAB `.db` comparison: validates exact length-prefixed record framing, normalizes
    only working-directory/temp path prefixes (and header creation date), and compares every
    remaining NUL-separated field strictly (reals within numeric tolerance)."""
    ra, rb = _parse_onelab_db(a), _parse_onelab_db(b)
    if ra is None or rb is None or len(ra) != len(rb):
        return False
    for fa_list, fb_list in zip(ra, rb):
        if len(fa_list) != len(fb_list):
            return False
        for fa, fb in zip(fa_list, fb_list):
            if fa != fb and not numbers_close(fa, fb):
                return False
    return True


BINARY_FORMATS = {".msh": msh_close, ".stl": stl_close, ".vtk": vtk_close, ".db": onelab_db_close}


def is_text(name: str, data: bytes) -> bool:
    return Path(name).suffix.lower() in TEXT_EXT or (b"\0" not in data[:4096] and len(data) < 50_000_000)


def _norm_int_token(tok: bytes) -> bytes:
    """Normalize a signed integer token without unbounded int() conversion."""
    neg = tok.startswith(b"-")
    digits = tok.lstrip(b"+-").lstrip(b"0")
    if not digits:
        return b"0"
    return (b"-" + digits) if neg else digits


def _exact_int_pair(ta: bytes, tb: bytes) -> bool:
    return bool(WHOLE.fullmatch(ta) and WHOLE.fullmatch(tb) and _norm_int_token(ta) == _norm_int_token(tb))


def _msh_ascii_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on integer-bearing fields of ASCII MSH files."""
    msh_starts = (b"$MeshFormat\n", b"$MeshFormat\r\n", b"$NOD\n", b"$NOD\r\n")
    if not (a.startswith(msh_starts) or b.startswith(msh_starts)):
        return True
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    n = len(la)
    i = 0
    ver = 1.0 if a.startswith((b"$NOD\n", b"$NOD\r\n")) else 4.1
    try:
        while i < n:
            sa, sb = la[i].strip(), lb[i].strip()
            if sa != sb:
                # Could be a line with numeric differences outside recognized section headers
                if sa.startswith(b"$") or sb.startswith(b"$"):
                    return False
                i += 1
                continue
            if sa == b"$MeshFormat":
                i += 1
                if i < n:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or len(ta) < 3:
                        return False
                    ver = float(ta[0])
                    if not (_exact_int_pair(ta[1], tb[1]) and _exact_int_pair(ta[2], tb[2])):
                        return False
                i += 1
                continue
            if sa == b"$PhysicalNames":
                i += 1
                if i >= n:
                    return False
                ca, cb = la[i].strip(), lb[i].strip()
                if not _exact_int_pair(ca, cb):
                    return False
                cnt = int(ca)
                i += 1
                for _ in range(cnt):
                    if i >= n:
                        return False
                    ta, tb = la[i].split(None, 2), lb[i].split(None, 2)
                    if len(ta) < 2 or len(tb) < 2 or not (_exact_int_pair(ta[0], tb[0]) and _exact_int_pair(ta[1], tb[1])):
                        return False
                    i += 1
                continue
            if sa == b"$Entities":
                i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != 4 or len(hb) != 4 or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                counts = [int(v) for v in ha]
                i += 1
                if ver < 4.0:
                    # MSH 2.x (-save_topology) / MSH 3.0 $Entities has no bounding-box floats:
                    # every token on every entity line is an integer.
                    for _ in range(sum(counts)):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or not ta or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                            return False
                        i += 1
                else:
                    for dim, cnt in enumerate(counts):
                        ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                        for _ in range(cnt):
                            if i >= n:
                                return False
                            ta, tb = la[i].split(), lb[i].split()
                            if len(ta) != len(tb) or len(ta) < 1 + ncoord + 1:
                                return False
                            if not _exact_int_pair(ta[0], tb[0]):
                                return False
                            for x, y in zip(ta[1 + ncoord:], tb[1 + ncoord:]):
                                if not _exact_int_pair(x, y):
                                    return False
                            i += 1
                continue
            if sa == b"$PartitionedEntities":
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                nghost = int(la[i].strip())
                i += 1
                for _ in range(max(0, nghost)):
                    if i >= n:
                        return False
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != 4 or len(hb) != 4 or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                counts = [int(v) for v in ha]
                i += 1
                for dim, cnt in enumerate(counts):
                    ncoord = 3 if (dim == 0 and ver >= 4.1) else 6
                    for _ in range(cnt):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or len(ta) < 4:
                            return False
                        if not all(_exact_int_pair(x, y) for x, y in zip(ta[:4], tb[:4])):
                            return False
                        npart = int(ta[3])
                        p_end = 4 + npart
                        if len(ta) < p_end or not all(_exact_int_pair(x, y) for x, y in zip(ta[4:p_end], tb[4:p_end])):
                            return False
                        if len(ta) > p_end + ncoord:
                            for x, y in zip(ta[p_end + ncoord:], tb[p_end + ncoord:]):
                                if not _exact_int_pair(x, y):
                                    return False
                        i += 1
                continue
            if sa in (b"$Nodes", b"$NOD", b"$ParametricNodes"):
                i += 1
                if i >= n:
                    return False
                ha, hb = la[i].split(), lb[i].split()
                if len(ha) != len(hb) or not ha or not all(_exact_int_pair(x, y) for x, y in zip(ha, hb)):
                    return False
                if sa == b"$Nodes" and ver >= 4.0:
                    nb_blocks = int(ha[0])
                    i += 1
                    for _ in range(nb_blocks):
                        if i >= n:
                            return False
                        ba, bb = la[i].split(), lb[i].split()
                        if len(ba) != len(bb) or len(ba) < 4 or not all(_exact_int_pair(x, y) for x, y in zip(ba, bb)):
                            return False
                        nn = int(ba[3])
                        i += 1
                        if ver >= 4.1:
                            for _ in range(nn):
                                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                                    return False
                                i += 1
                            i += nn  # coordinate lines
                        else:
                            for _ in range(nn):
                                if i >= n:
                                    return False
                                ta, tb = la[i].split(), lb[i].split()
                                if not ta or not tb or not _exact_int_pair(ta[0], tb[0]):
                                    return False
                                i += 1
                else:
                    nn = int(ha[0])
                    i += 1
                    for _ in range(nn):
                        if i >= n:
                            return False
                        ta, tb = la[i].split(), lb[i].split()
                        if len(ta) != len(tb) or not ta or not _exact_int_pair(ta[0], tb[0]):
                            return False
                        if sa == b"$ParametricNodes" and len(ta) >= 6:
                            if not (_exact_int_pair(ta[4], tb[4]) and _exact_int_pair(ta[5], tb[5])):
                                return False
                        elif sa == b"$Nodes" and 3.0 <= ver < 4.0:
                            if len(ta) >= 5 and not _exact_int_pair(ta[4], tb[4]):
                                return False
                            if len(ta) >= 6 and not _exact_int_pair(ta[5], tb[5]):
                                return False
                        i += 1
                continue
            if sa in (b"$Elements", b"$GhostElements", b"$ELM"):
                end_tok = b"$ENDELM" if sa == b"$ELM" else (b"$End" + sa[1:])
                i += 1
                while i < n and la[i].strip() != end_tok:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                continue
            if sa == b"$Periodic":
                i += 1
                while i < n and la[i].strip() != b"$EndPeriodic":
                    ta, tb = la[i].split(), lb[i].split()
                    if ta and tb and ta[0] == b"Affine" and tb[0] == b"Affine":
                        i += 1
                        continue
                    if len(ta) == 17 and len(tb) == 17 and ta[0] == b"16" and tb[0] == b"16":
                        i += 1
                        continue
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
                continue
            if sa in (b"$NodeData", b"$ElementData", b"$ElementNodeData"):
                end_tok = b"$End" + sa[1:]
                id_cols = 2 if sa == b"$ElementNodeData" else 1
                i += 1
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_str = int(la[i].strip())
                i += 1 + max(0, n_str)
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_real = int(la[i].strip())
                i += 1 + max(0, n_real)
                if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                    return False
                n_int = int(la[i].strip())
                i += 1
                for _ in range(max(0, n_int)):
                    if i >= n or not _exact_int_pair(la[i].strip(), lb[i].strip()):
                        return False
                    i += 1
                while i < n and la[i].strip() != end_tok:
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or len(ta) < id_cols:
                        return False
                    if not all(_exact_int_pair(ta[k], tb[k]) for k in range(id_cols)):
                        return False
                    i += 1
                continue
            i += 1
    except (ValueError, IndexError):
        return False
    return True


def _inp_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on node IDs and element connectivity in .inp files."""
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    sec = b""
    for ra, rb in zip(la, lb):
        sa, sb = ra.strip(), rb.strip()
        if not sa or sa.startswith(b"**"):
            continue
        if sa.startswith(b"*"):
            sec = sa.upper()
            continue
        pa = [p.strip() for p in sa.split(b",") if p.strip()]
        pb = [p.strip() for p in sb.split(b",") if p.strip()]
        if len(pa) != len(pb):
            return False
        if sec.startswith(b"*NODE") and pa:
            if not _exact_int_pair(pa[0], pb[0]):
                return False
        elif sec.startswith(b"*ELEMENT"):
            if not all(_exact_int_pair(x, y) for x, y in zip(pa, pb)):
                return False
        elif sec.startswith((b"*NSET", b"*ELSET")):
            for x, y in zip(pa, pb):
                if NUM.fullmatch(x) or NUM.fullmatch(y):
                    if not _exact_int_pair(x, y):
                        return False
    return True


def _unv_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on dataset 2411 headers and 2412 elements in .unv files."""
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb):
        return False
    n = len(la)
    i = 0
    while i < n:
        if la[i].strip() == b"-1" and i + 1 < n:
            ds = la[i + 1].strip()
            i += 2
            if ds == b"2411":
                while i < n and la[i].strip() != b"-1":
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 2
            elif ds == b"2412":
                while i < n and la[i].strip() != b"-1":
                    ta, tb = la[i].split(), lb[i].split()
                    if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta, tb)):
                        return False
                    i += 1
            else:
                while i < n and la[i].strip() != b"-1":
                    i += 1
        i += 1
    return True


def _vtk_ascii_integers_exact(a: bytes, b: bytes) -> bool:
    """Enforce exact integer syntax and equality on ASCII VTK connectivity and cell-type sections."""
    if not (a.startswith(b"# vtk DataFile") and b.startswith(b"# vtk DataFile")):
        return True
    la, lb = a.splitlines(), b.splitlines()
    if len(la) != len(lb) or len(la) < 4:
        return False
    if la[2].strip().upper() != b"ASCII" or lb[2].strip().upper() != b"ASCII":
        return True
    n = len(la)
    i = 3
    try:
        while i < n:
            ta, tb = la[i].split(), lb[i].split()
            if not ta:
                i += 1
                continue
            kw = ta[0].upper()
            if kw in (b"POINTS", b"POINT_DATA", b"CELL_DATA") and len(ta) >= 2:
                if len(ta) != len(tb) or not _exact_int_pair(ta[1], tb[1]):
                    return False
                i += 1
                continue
            if kw == b"DIMENSIONS" and len(ta) >= 2:
                if len(ta) != len(tb) or not all(_exact_int_pair(x, y) for x, y in zip(ta[1:], tb[1:])):
                    return False
                i += 1
                continue
            if kw in (b"CELLS", b"VERTICES", b"LINES", b"POLYGONS", b"TRIANGLE_STRIPS") and len(ta) >= 3:
                if len(ta) != len(tb) or not (_exact_int_pair(ta[1], tb[1]) and _exact_int_pair(ta[2], tb[2])):
                    return False
                need = int(ta[2])
                i += 1
                seen = 0
                while i < n and seen < need:
                    ra, rb = la[i].split(), lb[i].split()
                    if len(ra) != len(rb):
                        return False
                    if not ra:
                        i += 1
                        continue
                    if not all(_exact_int_pair(x, y) for x, y in zip(ra, rb)):
                        return False
                    seen += len(ra)
                    i += 1
                continue
            if kw == b"CELL_TYPES" and len(ta) >= 2:
                if len(ta) != len(tb) or not _exact_int_pair(ta[1], tb[1]):
                    return False
                need = int(ta[1])
                i += 1
                seen = 0
                while i < n and seen < need:
                    ra, rb = la[i].split(), lb[i].split()
                    if len(ra) != len(rb):
                        return False
                    if not ra:
                        i += 1
                        continue
                    if not all(_exact_int_pair(x, y) for x, y in zip(ra, rb)):
                        return False
                    seen += len(ra)
                    i += 1
                continue
            i += 1
    except (ValueError, IndexError):
        return False
    return True


def _mesh_integer_fields_exact(name: str, a: bytes, b: bytes) -> bool:
    ext = Path(name).suffix.lower()
    if ext == ".msh":
        return _msh_ascii_integers_exact(a, b)
    if ext == ".inp":
        return _inp_integers_exact(a, b)
    if ext == ".unv":
        return _unv_integers_exact(a, b)
    if ext == ".vtk":
        return _vtk_ascii_integers_exact(a, b)
    return True


def _template_and_nums(data: bytes) -> tuple[list[bytes], list[bytes]]:
    """Split text into literal chunks (keeping quoted strings intact) and unquoted numeric tokens."""
    chunks: list[bytes] = []
    nums: list[bytes] = []
    pos = 0
    for qm in QUOTE.finditer(data):
        seg = data[pos:qm.start()]
        chunks.extend(NUM.split(seg))
        nums.extend(NUM.findall(seg))
        chunks.append(qm.group(0))
        pos = qm.end()
    tail = data[pos:]
    chunks.extend(NUM.split(tail))
    nums.extend(NUM.findall(tail))
    return chunks, nums


def numbers_close(a: bytes, b: bytes) -> bool:
    """Same text once unquoted numbers are taken out, and every pair of numbers within tolerance.
    Quoted strings are compared literally so labels like `"contact1.2"` never fuzz-match. Two
    whole numbers (tags, counts, indices) must be equal: the tolerance is for reals, and at
    1e-6 relative it would take node 1000001 for node 1000000. A whole number against a real
    passes only as round-off (the values differ, within tolerance), never as another spelling."""
    chunks_a, nums_a = _template_and_nums(a)
    chunks_b, nums_b = _template_and_nums(b)
    if chunks_a != chunks_b or len(nums_a) != len(nums_b):
        return False
    for x, y in zip(nums_a, nums_b):
        if x == y:
            continue
        wx, wy = WHOLE.fullmatch(x), WHOLE.fullmatch(y)
        if wx and wy:
            if _norm_int_token(x) != _norm_int_token(y):   # "-0" and "0" are the same number
                return False
            continue
        if len(x) > MAX_NUM_TOKEN_LEN or len(y) > MAX_NUM_TOKEN_LEN:
            return False
        try:
            fx = float(x.replace(b"D", b"e").replace(b"d", b"e"))
            fy = float(y.replace(b"D", b"e").replace(b"d", b"e"))
        except ValueError:
            return False
        if (wx or wy) and fx == fy and fx != 0.0:
            # a nonzero whole number written as a real on one side only ("2" against "2.0" or "2e0"):
            # a different format, not round-off; zero ("0" against "0.0" or "-0.0") is allowed since
            # floating-point coordinates landing on zero may format either way
            return False
        # fail closed: an overflow (1e999 -> inf) or nan never matches a different number
        if not (math.isfinite(fx) and math.isfinite(fy)
                and abs(fx - fy) <= max(ABS_TOL, REL_TOL * max(abs(fx), abs(fy)))):
            return False
    return True


INSPECT_UID = 10002             # tools parse untrusted files as this user (not the submission's 10001), on private copies
HDF5_EXT = {".cgns", ".med", ".mmed", ".h5"}
GZ_EXT = {".svgz", ".epsz", ".gz"}
MAX_EXPANDED = 512 * 2**20


class _Box:
    """A private folder holding copies of the files to inspect; tools run in it as INSPECT_UID
    when the grader is root (a crafted image, PDF or HDF5 file then cannot act as root)."""

    def __init__(self, files: dict[str, Path]):
        self.td = tempfile.mkdtemp(prefix="cmp-")
        self.root = os.geteuid() == 0
        for name, src in files.items():
            dst = Path(self.td) / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        if self.root:
            for dirpath, dirnames, filenames in os.walk(self.td):
                for n in [dirpath, *[os.path.join(dirpath, x) for x in dirnames + filenames]]:
                    os.lchown(n, INSPECT_UID, INSPECT_UID)
            os.chmod(self.td, 0o700)

    def run(self, argv: list[str], cwd: str | None = None, **kw) -> subprocess.CompletedProcess:
        who = dict(user=INSPECT_UID, group=INSPECT_UID, extra_groups=[]) if self.root else {}
        path_env = "/usr/bin:/bin" if self.root else os.environ.get("PATH", "/usr/bin:/bin")
        return subprocess.run(argv, cwd=cwd or self.td, capture_output=True, timeout=300,
                              env={"PATH": path_env, "LC_ALL": "C", "HOME": self.td}, **who, **kw)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.td, ignore_errors=True)


def _norm_img_in(box: _Box, src: str, dst: str, blank: bool) -> None:
    """Normalize any raster image to an explicit 8-bit sRGB TrueColorAlpha PNG."""
    argv = ["convert", src, "-colorspace", "sRGB", "-alpha", "on", "-type", "TrueColorAlpha"]
    if blank:
        argv.extend(["-fill", "black", "-draw", STATUS_BAR])
    argv.append(f"PNG32:{dst}")
    box.run(argv, check=True)


def _ae_in(box: _Box, ia: str, ib: str, blank: bool) -> tuple[int, int] | None:
    """(differing pixels, total pixels) of two single-frame images in the box, or None if not comparable."""
    na, nb = f"_norm_a_{os.path.basename(ia)}.png", f"_norm_b_{os.path.basename(ib)}.png"
    _norm_img_in(box, ia, na, blank)
    _norm_img_in(box, ib, nb, blank)
    lines_a = box.run(["identify", "-format", "%w %h\n", na], text=True, check=True).stdout.strip().splitlines()
    lines_b = box.run(["identify", "-format", "%w %h\n", nb], text=True, check=True).stdout.strip().splitlines()
    if not lines_a or lines_a != lines_b:
        return None
    size = lines_a[0].split()
    r = box.run(["compare", "-fuzz", FUZZ, "-metric", "AE", na, nb, "null:"], text=True)
    if r.returncode not in (0, 1):
        return None
    toks = r.stderr.strip().split()
    if not toks:
        return None
    return int(float(toks[0])), int(size[0]) * int(size[1])


_IMG_FMT_ALIAS = {
    "PNG": "PNG", "PNG00": "PNG", "PNG8": "PNG", "PNG24": "PNG", "PNG32": "PNG", "PNG48": "PNG", "PNG64": "PNG",
    "JPEG": "JPEG", "JPG": "JPEG", "JPE": "JPEG", "PJPEG": "JPEG",
    "GIF": "GIF", "GIF87": "GIF",
    "BMP": "BMP", "BMP2": "BMP", "BMP3": "BMP",
    "TGA": "TGA", "TARGA": "TGA",
}
_EXT_EXPECTED_FMT = {
    ".png": frozenset({"PNG"}),
    ".jpg": frozenset({"JPEG"}),
    ".jpeg": frozenset({"JPEG"}),
    ".gif": frozenset({"GIF"}),
    ".ppm": frozenset({"PPM"}),
    ".pgm": frozenset({"PGM"}),
    ".pnm": frozenset({"PPM", "PGM", "PBM", "PNM"}),
    ".bmp": frozenset({"BMP"}),
    ".tga": frozenset({"TGA"}),
}


def _norm_img_fmt(fmt: str) -> str:
    u = fmt.upper()
    return _IMG_FMT_ALIAS.get(u, u)


def _parse_identify_fmt_size(lines: list[str]) -> list[tuple[str, str, str]] | None:
    if not lines:
        return None
    out: list[tuple[str, str, str]] = []
    for ln in lines:
        parts = ln.split()
        if len(parts) != 3:
            return None
        out.append((_norm_img_fmt(parts[0]), parts[1], parts[2]))
    return out


def same_image(pa: Path, pb: Path, ext: str = "") -> bool:
    if pa.read_bytes() == pb.read_bytes():
        return True
    ext = (ext or Path(pa).suffix or Path(pb).suffix).lower()
    blank = Path(pa).name.startswith("shot_")
    try:
        with _Box({f"a{ext}": pa, f"b{ext}": pb}) as box:
            fa, fb = f"a{ext}", f"b{ext}"
            lines_a = box.run(["identify", "-format", "%m %w %h\n", fa], text=True, check=True).stdout.strip().splitlines()
            lines_b = box.run(["identify", "-format", "%m %w %h\n", fb], text=True, check=True).stdout.strip().splitlines()
            meta_a = _parse_identify_fmt_size(lines_a)
            meta_b = _parse_identify_fmt_size(lines_b)
            if not meta_a or meta_a != meta_b:
                return False
            expected_fmts = _EXT_EXPECTED_FMT.get(ext)
            if expected_fmts is not None and any(fmt not in expected_fmts for fmt, _, _ in meta_a):
                return False
            if len(meta_a) > 1:
                # Multi-frame image (e.g. animated GIF): coalesce to explicit sRGB PNG32 and check every frame
                for tag, src in (("a", fa), ("b", fb)):
                    box.run(
                        ["convert", src, "-coalesce", "-colorspace", "sRGB", "-alpha", "on",
                         "-type", "TrueColorAlpha", f"PNG32:{tag}_f-%04d.png"],
                        check=True,
                    )
                frames_a = sorted(x for x in os.listdir(box.td) if x.startswith("a_f-"))
                frames_b = sorted(x for x in os.listdir(box.td) if x.startswith("b_f-"))
                if len(frames_a) != len(frames_b) or len(frames_a) != len(meta_a):
                    return False
                for pfa, pfb in zip(frames_a, frames_b):
                    r = _ae_in(box, pfa, pfb, blank)
                    if r is None or r[0] > PIXEL_SHARE * r[1]:
                        return False
                return True
            r = _ae_in(box, fa, fb, blank)
            return r is not None and r[0] <= PIXEL_SHARE * r[1]
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return False


def _compare_rgba_mesh_render(
    raw_a: bytes, raw_b: bytes, w: int, h: int, viewport: tuple[int, int, int, int] | None,
) -> bool:
    """Compare two normalized 8-bit RGBA renders of a generated unstructured mesh:
    - Any pixels outside `viewport` (UI chrome, dialogs, module tree, status buttons) must match strictly
      within PIXEL_SHARE (0.1%) at 2% channel fuzz.
    - Inside `viewport` (or the whole image when `viewport` is None), require matching background color,
      non-empty foreground, silhouette IoU >= 0.96, foreground bounding box within <= 4 px, and matching
      foreground RGB means (within 15/255)."""
    expected_len = w * h * 4
    if len(raw_a) != expected_len or len(raw_b) != expected_len:
        return False

    vx0, vy0, vx1, vy1 = viewport if viewport is not None else (0, 0, w, h)
    vx0, vy0 = max(0, min(w, vx0)), max(0, min(h, vy0))
    vx1, vy1 = max(vx0, min(w, vx1)), max(vy0, min(h, vy1))

    # 1. Strict UI chrome check outside the OpenGL viewport
    if viewport is not None:
        chrome_total = w * h - (vx1 - vx0) * (vy1 - vy0)
        if chrome_total > 0:
            chrome_diff = 0
            max_chrome_diff = int(PIXEL_SHARE * chrome_total)
            for y in range(h):
                row_off = y * w * 4
                if vy0 <= y < vy1:
                    x_ranges = ((0, vx0), (vx1, w))
                else:
                    x_ranges = ((0, w),)
                for xs, xe in x_ranges:
                    off = row_off + xs * 4
                    end = row_off + xe * 4
                    while off < end:
                        if (
                            abs(raw_a[off] - raw_b[off]) > 5
                            or abs(raw_a[off + 1] - raw_b[off + 1]) > 5
                            or abs(raw_a[off + 2] - raw_b[off + 2]) > 5
                            or abs(raw_a[off + 3] - raw_b[off + 3]) > 5
                        ):
                            chrome_diff += 1
                            if chrome_diff > max_chrome_diff:
                                return False
                        off += 4

    # 2. Sample viewport background color from its four interior corners and per-row left/right
    # borders (supports both flat backgrounds and Gmsh's default vertical gradient).
    vw, vh = vx1 - vx0, vy1 - vy0
    if vw < 4 or vh < 4:
        return False
    corners = (
        (vx0 + 2, vy0 + 2),
        (vx1 - 3, vy0 + 2),
        (vx0 + 2, vy1 - 3),
        (vx1 - 3, vy1 - 3),
    )

    def _bg_rgba(buf: bytes) -> tuple[int, int, int, int]:
        rs = sorted(buf[(cy * w + cx) * 4] for cx, cy in corners)
        gs = sorted(buf[(cy * w + cx) * 4 + 1] for cx, cy in corners)
        bs = sorted(buf[(cy * w + cx) * 4 + 2] for cx, cy in corners)
        al = sorted(buf[(cy * w + cx) * 4 + 3] for cx, cy in corners)
        return rs[1], gs[1], bs[1], al[1]

    bga = _bg_rgba(raw_a)
    bgb = _bg_rgba(raw_b)
    if max(abs(bga[i] - bgb[i]) for i in range(4)) > 10:
        return False

    # Build per-row background colors so Gmsh's vertical background gradient is not misclassified
    # as foreground; fall back to corner median on rows where left/right border pixels disagree.
    row_bga: list[tuple[int, int, int, int]] = []
    row_bgb: list[tuple[int, int, int, int]] = []
    lx, rx = vx0 + 2, vx1 - 3
    for y in range(vy0, vy1):
        row_off = y * w * 4
        la_off, ra_off = row_off + lx * 4, row_off + rx * 4
        if (
            abs(raw_a[la_off] - raw_a[ra_off]) <= 10
            and abs(raw_a[la_off + 1] - raw_a[ra_off + 1]) <= 10
            and abs(raw_a[la_off + 2] - raw_a[ra_off + 2]) <= 10
            and abs(raw_a[la_off + 3] - raw_a[ra_off + 3]) <= 10
            and abs(raw_b[la_off] - raw_b[ra_off]) <= 10
            and abs(raw_b[la_off + 1] - raw_b[ra_off + 1]) <= 10
            and abs(raw_b[la_off + 2] - raw_b[ra_off + 2]) <= 10
            and abs(raw_b[la_off + 3] - raw_b[ra_off + 3]) <= 10
        ):
            r_a = (
                (raw_a[la_off] + raw_a[ra_off]) // 2,
                (raw_a[la_off + 1] + raw_a[ra_off + 1]) // 2,
                (raw_a[la_off + 2] + raw_a[ra_off + 2]) // 2,
                (raw_a[la_off + 3] + raw_a[ra_off + 3]) // 2,
            )
            r_b = (
                (raw_b[la_off] + raw_b[ra_off]) // 2,
                (raw_b[la_off + 1] + raw_b[ra_off + 1]) // 2,
                (raw_b[la_off + 2] + raw_b[ra_off + 2]) // 2,
                (raw_b[la_off + 3] + raw_b[ra_off + 3]) // 2,
            )
            if max(abs(r_a[i] - r_b[i]) for i in range(4)) > 12:
                return False
            row_bga.append(r_a)
            row_bgb.append(r_b)
        else:
            row_bga.append(bga)
            row_bgb.append(bgb)

    # 3. Viewport silhouette, bounding box, foreground color/alpha mean, and row-span hull fallback for wireframes
    fg_a = fg_b = inter = union = 0
    ax0, ay0, ax1, ay1 = vx1, vy1, vx0 - 1, vy0 - 1
    bx0, by0, bx1, by1 = vx1, vy1, vx0 - 1, vy0 - 1
    sa_r = sa_g = sa_b = sa_a = 0
    sb_r = sb_g = sb_b = sb_a = 0
    hull_inter = hull_union = 0

    for y in range(vy0, vy1):
        row_off = y * w * 4
        rbg_a = row_bga[y - vy0]
        rbg_b = row_bgb[y - vy0]
        r_ax0, r_ax1 = vx1, vx0 - 1
        r_bx0, r_bx1 = vx1, vx0 - 1
        for x in range(vx0, vx1):
            off = row_off + x * 4
            ra, ga, ba, aa = raw_a[off], raw_a[off + 1], raw_a[off + 2], raw_a[off + 3]
            rb, gb, bb, ab = raw_b[off], raw_b[off + 1], raw_b[off + 2], raw_b[off + 3]
            ia = aa > 15 and max(abs(ra - rbg_a[0]), abs(ga - rbg_a[1]), abs(ba - rbg_a[2]), abs(aa - rbg_a[3])) > 15
            ib = ab > 15 and max(abs(rb - rbg_b[0]), abs(gb - rbg_b[1]), abs(bb - rbg_b[2]), abs(ab - rbg_b[3])) > 15
            if ia:
                fg_a += 1
                sa_r += ra
                sa_g += ga
                sa_b += ba
                sa_a += aa
                if x < ax0:
                    ax0 = x
                if x > ax1:
                    ax1 = x
                if y < ay0:
                    ay0 = y
                if y > ay1:
                    ay1 = y
                if x < r_ax0:
                    r_ax0 = x
                if x > r_ax1:
                    r_ax1 = x
            if ib:
                fg_b += 1
                sb_r += rb
                sb_g += gb
                sb_b += bb
                sb_a += ab
                if x < bx0:
                    bx0 = x
                if x > bx1:
                    bx1 = x
                if y < by0:
                    by0 = y
                if y > by1:
                    by1 = y
                if x < r_bx0:
                    r_bx0 = x
                if x > r_bx1:
                    r_bx1 = x
            if ia and ib:
                inter += 1
                union += 1
            elif ia or ib:
                union += 1
        ha = r_ax1 >= r_ax0
        hb = r_bx1 >= r_bx0
        if ha and hb:
            lo = max(r_ax0, r_bx0)
            hi = min(r_ax1, r_bx1)
            if hi >= lo:
                hull_inter += hi - lo + 1
            hull_union += (r_ax1 - r_ax0 + 1) + (r_bx1 - r_bx0 + 1) - (max(0, hi - lo + 1))
        elif ha:
            hull_union += r_ax1 - r_ax0 + 1
        elif hb:
            hull_union += r_bx1 - r_bx0 + 1

    if fg_a == 0 or fg_b == 0 or union == 0:
        return fg_a == 0 and fg_b == 0
    if max(abs(ax0 - bx0), abs(ay0 - by0), abs(ax1 - bx1), abs(ay1 - by1)) > 4:
        return False

    mean_a = (sa_r / fg_a, sa_g / fg_a, sa_b / fg_a, sa_a / fg_a)
    mean_b = (sb_r / fg_b, sb_g / fg_b, sb_b / fg_b, sb_a / fg_b)
    if max(abs(mean_a[i] - mean_b[i]) for i in range(4)) > 18.0:
        return False

    # 4. Coarse spatial RGB grid check over the union foreground bounding box:
    # catches left-right/regional color swaps that share global foreground RGB means while
    # tolerating shifted 1-px interior triangulation edges.
    ux0, uy0 = min(ax0, bx0), min(ay0, by0)
    ux1, uy1 = max(ax1, bx1), max(ay1, by1)
    fw, fh = ux1 - ux0 + 1, uy1 - uy0 + 1
    nx = max(2, min(8, fw // 8))
    ny = max(2, min(8, fh // 8))
    ntiles = nx * ny
    t_ar = [0] * ntiles
    t_ag = [0] * ntiles
    t_ab = [0] * ntiles
    t_ac = [0] * ntiles
    t_br = [0] * ntiles
    t_bg = [0] * ntiles
    t_bb = [0] * ntiles
    t_bc = [0] * ntiles
    for y in range(uy0, uy1 + 1):
        ty = min(ny - 1, ((y - uy0) * ny) // fh)
        row_off = y * w * 4
        rbg_a = row_bga[y - vy0]
        rbg_b = row_bgb[y - vy0]
        trow = ty * nx
        for x in range(ux0, ux1 + 1):
            tx = min(nx - 1, ((x - ux0) * nx) // fw)
            ti = trow + tx
            off = row_off + x * 4
            ra, ga, ba, aa = raw_a[off], raw_a[off + 1], raw_a[off + 2], raw_a[off + 3]
            rb, gb, bb, ab = raw_b[off], raw_b[off + 1], raw_b[off + 2], raw_b[off + 3]
            if aa > 15 and max(abs(ra - rbg_a[0]), abs(ga - rbg_a[1]), abs(ba - rbg_a[2]), abs(aa - rbg_a[3])) > 15:
                t_ar[ti] += ra
                t_ag[ti] += ga
                t_ab[ti] += ba
                t_ac[ti] += 1
            if ab > 15 and max(abs(rb - rbg_b[0]), abs(gb - rbg_b[1]), abs(bb - rbg_b[2]), abs(ab - rbg_b[3])) > 15:
                t_br[ti] += rb
                t_bg[ti] += gb
                t_bb[ti] += bb
                t_bc[ti] += 1

    tile_errs: list[float] = []
    for ti in range(ntiles):
        ca, cb = t_ac[ti], t_bc[ti]
        if ca >= 4 and cb >= 4:
            err = (
                abs(t_ar[ti] / ca - t_br[ti] / cb)
                + abs(t_ag[ti] / ca - t_bg[ti] / cb)
                + abs(t_ab[ti] / ca - t_bb[ti] / cb)
            ) / 3.0
            tile_errs.append(err)
            if err > 45.0:
                return False
    if tile_errs and (sum(tile_errs) / len(tile_errs)) > 18.0:
        return False

    raw_iou = inter / union
    if raw_iou >= 0.96:
        return True
    # Wireframe/sparse mesh renders where interior edges shift: check filled row-span silhouette IoU + density
    vp_area = vw * vh
    if hull_union > 0 and (hull_inter / hull_union) >= 0.96 and (fg_a / vp_area) < 0.40:
        ratio = fg_b / fg_a
        if 0.6 <= ratio <= 1.7:
            return True
    return False


_SVG_NAMED_COLORS: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "lime": (0, 255, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "aqua": (0, 255, 255),
    "magenta": (255, 0, 255),
    "fuchsia": (255, 0, 255),
    "silver": (192, 192, 192),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
    "purple": (128, 0, 128),
    "teal": (0, 128, 128),
    "navy": (0, 0, 128),
    "orange": (255, 165, 0),
    "brown": (165, 42, 42),
    "pink": (255, 192, 203),
    "gold": (255, 215, 0),
}


def _parse_svg_color(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    s = raw.strip().lower()
    if not s or s in ("none", "transparent"):
        return None
    if s in _SVG_NAMED_COLORS:
        return _SVG_NAMED_COLORS[s]
    if s.startswith("#"):
        h = s[1:]
        try:
            if len(h) == 3:
                return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
            if len(h) == 4:
                if int(h[3] * 2, 16) <= 2:
                    return None
                return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
            if len(h) == 6:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
            if len(h) == 8:
                if int(h[6:8], 16) <= 2:
                    return None
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            return None
        return None
    m = re.match(r"rgba?\(\s*([^)]+)\s*\)$", s)
    if m:
        parts = [p.strip() for p in re.split(r"[\s,/]+", m.group(1).strip()) if p.strip()]
        if len(parts) not in (3, 4):
            return None
        try:
            if len(parts) == 4:
                a_s = parts[3]
                a = float(a_s[:-1]) / 100.0 if a_s.endswith("%") else float(a_s)
                if a <= 0.01:
                    return None
            rgb = []
            for p in parts[:3]:
                v = float(p[:-1]) * 2.55 if p.endswith("%") else float(p)
                rgb.append(max(0, min(255, int(round(v)))))
            return (rgb[0], rgb[1], rgb[2])
        except ValueError:
            return None
    return None


def _parse_svg_float(val: str | None, default: float) -> float:
    if val is None:
        return default
    s = val.strip().lower()
    if not s or s == "inherit":
        return default
    m = re.match(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", s)
    if not m:
        return default
    try:
        v = float(m.group(0))
        if s.endswith("%"):
            v /= 100.0
        return v
    except ValueError:
        return default


def _parse_svg_style_map(elem) -> dict[str, str]:
    props: dict[str, str] = {}
    for k in ("display", "visibility", "opacity", "fill", "stroke", "fill-opacity", "stroke-opacity", "stroke-width"):
        v = elem.attrib.get(k)
        if v is not None:
            props[k] = v.strip().lower()
    style = elem.attrib.get("style")
    if style:
        for decl in style.split(";"):
            if ":" in decl:
                k, v = decl.split(":", 1)
                k = k.strip().lower()
                v = v.strip().lower()
                if k and v:
                    props[k] = v
    return props


def _parse_svg_scene_signature(data: bytes) -> dict | None:
    """Extract structural, visible text, color distribution, bounding-box, and coarse
    per-cell spatial/color occupancy signature from an SVG document for generated-mesh
    render equivalence."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    if not root.tag.endswith("svg"):
        return None
    vb = (root.attrib.get("viewBox") or "").strip()
    w_attr = (root.attrib.get("width") or "").strip()
    h_attr = (root.attrib.get("height") or "").strip()
    if vb:
        vparts = [float(x) for x in re.split(r"[\s,]+", vb) if x]
        if len(vparts) != 4 or vparts[2] <= 0 or vparts[3] <= 0:
            return None
        vx0, vy0, vw, vh = vparts
    else:
        mw = re.match(r"([0-9.]+)", w_attr)
        mh = re.match(r"([0-9.]+)", h_attr)
        if not (mw and mh):
            return None
        vx0, vy0, vw, vh = 0.0, 0.0, float(mw.group(1)), float(mh.group(1))
        if vw <= 0 or vh <= 0:
            return None

    non_rendering_tags = {"defs", "clipPath", "mask", "symbol", "pattern", "title", "desc", "metadata", "style"}
    num_rx = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
    bg_rgb: tuple[int, int, int] = (255, 255, 255)
    texts: list[str] = []
    # Each entry: (pts, visible_colors_with_weights)
    prims: list[tuple[list[tuple[float, float]], list[tuple[tuple[int, int, int], float]]]] = []

    def _is_full_canvas(pts_list: list[tuple[float, float]]) -> bool:
        if len(pts_list) < 4:
            return False
        xs = [p[0] for p in pts_list]
        ys = [p[1] for p in pts_list]
        if (max(xs) - min(xs)) < 0.95 * vw or (max(ys) - min(ys)) < 0.95 * vh:
            return False
        area2 = 0.0
        n = len(pts_list)
        for k in range(n):
            x0, y0 = pts_list[k]
            x1, y1 = pts_list[(k + 1) % n]
            area2 += x0 * y1 - x1 * y0
        return abs(area2) * 0.5 >= 0.98 * vw * vh

    def _walk(elem, state: dict) -> None:
        nonlocal bg_rgb
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag in non_rendering_tags:
            return
        props = _parse_svg_style_map(elem)
        if props.get("display") == "none":
            return
        eff_opacity = state["opacity"] * max(0.0, min(1.0, _parse_svg_float(props.get("opacity"), 1.0)))
        if eff_opacity <= 0.01:
            return
        vis = props.get("visibility", state["visibility"])
        if vis == "inherit":
            vis = state["visibility"]
        fill_raw = props.get("fill", state["fill"])
        if fill_raw == "inherit":
            fill_raw = state["fill"]
        stroke_raw = props.get("stroke", state["stroke"])
        if stroke_raw == "inherit":
            stroke_raw = state["stroke"]
        fill_op = _parse_svg_float(props.get("fill-opacity"), state["fill_opacity"])
        stroke_op = _parse_svg_float(props.get("stroke-opacity"), state["stroke_opacity"])
        stroke_w = _parse_svg_float(props.get("stroke-width"), state["stroke_width"])
        cur = {
            "opacity": eff_opacity,
            "visibility": vis,
            "fill": fill_raw,
            "stroke": stroke_raw,
            "fill_opacity": max(0.0, min(1.0, fill_op)),
            "stroke_opacity": max(0.0, min(1.0, stroke_op)),
            "stroke_width": max(0.0, stroke_w),
        }

        if vis not in ("hidden", "collapse"):
            fill_rgb = _parse_svg_color(cur["fill"]) if (eff_opacity * cur["fill_opacity"]) > 0.01 else None
            stroke_rgb = (
                _parse_svg_color(cur["stroke"])
                if (eff_opacity * cur["stroke_opacity"]) > 0.01 and cur["stroke_width"] > 0.0
                else None
            )
            if tag == "text":
                txt = "".join(elem.itertext()).strip()
                if txt and (fill_rgb is not None or stroke_rgb is not None):
                    # Store raw text with its paint colors; filter against final bg_rgb after traversal
                    texts.append((txt, fill_rgb, stroke_rgb))
            elif tag in ("polygon", "polyline", "line", "path", "rect", "circle", "ellipse"):
                e_pts: list[tuple[float, float]] = []
                if tag in ("polygon", "polyline"):
                    nums = [float(x) for x in num_rx.findall(elem.attrib.get("points", ""))]
                    for k in range(0, len(nums) - 1, 2):
                        e_pts.append((nums[k], nums[k + 1]))
                elif tag == "line":
                    try:
                        e_pts.append((float(elem.attrib["x1"]), float(elem.attrib["y1"])))
                        e_pts.append((float(elem.attrib["x2"]), float(elem.attrib["y2"])))
                    except (KeyError, ValueError):
                        pass
                elif tag == "path":
                    nums = [float(x) for x in num_rx.findall(elem.attrib.get("d", ""))]
                    for k in range(0, len(nums) - 1, 2):
                        e_pts.append((nums[k], nums[k + 1]))
                elif tag == "rect":
                    try:
                        rx = float(elem.attrib.get("x", "0"))
                        ry = float(elem.attrib.get("y", "0"))
                        rw = float(elem.attrib.get("width", "0"))
                        rh = float(elem.attrib.get("height", "0"))
                        if rw > 0 and rh > 0:
                            e_pts = [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)]
                    except ValueError:
                        pass
                elif tag == "circle":
                    try:
                        cx = float(elem.attrib.get("cx", "0"))
                        cy = float(elem.attrib.get("cy", "0"))
                        cr = float(elem.attrib.get("r", "0"))
                        if cr > 0:
                            e_pts = [(cx, cy)]
                    except ValueError:
                        pass
                elif tag == "ellipse":
                    try:
                        cx = float(elem.attrib.get("cx", "0"))
                        cy = float(elem.attrib.get("cy", "0"))
                        erx = float(elem.attrib.get("rx", "0"))
                        ery = float(elem.attrib.get("ry", "0"))
                        if erx > 0 and ery > 0:
                            e_pts = [(cx, cy)]
                    except ValueError:
                        pass

                if e_pts:
                    if tag in ("rect", "polygon") and _is_full_canvas(e_pts):
                        if fill_rgb is not None and stroke_rgb is None:
                            bg_rgb = fill_rgb
                            return
                        if fill_rgb is not None:
                            bg_rgb = fill_rgb
                    # Estimate geometric weight for color distribution
                    perim = 1.0
                    if len(e_pts) >= 2:
                        perim = sum(
                            ((e_pts[k + 1][0] - e_pts[k][0]) ** 2 + (e_pts[k + 1][1] - e_pts[k][1]) ** 2) ** 0.5
                            for k in range(len(e_pts) - 1)
                        )
                    c_entries: list[tuple[tuple[int, int, int], float]] = []
                    if fill_rgb is not None and tag not in ("polyline", "line"):
                        c_entries.append((fill_rgb, max(1.0, perim)))
                    if stroke_rgb is not None:
                        c_entries.append((stroke_rgb, max(1.0, perim * max(0.5, cur["stroke_width"]))))
                    if c_entries:
                        prims.append((e_pts, c_entries))

        for child in elem:
            _walk(child, cur)

    _walk(
        root,
        {
            "opacity": 1.0,
            "visibility": "visible",
            "fill": "black",
            "stroke": "none",
            "fill_opacity": 1.0,
            "stroke_opacity": 1.0,
            "stroke_width": 1.0,
        },
    )

    def _visible_vs_bg(rgb: tuple[int, int, int]) -> bool:
        return max(abs(rgb[0] - bg_rgb[0]), abs(rgb[1] - bg_rgb[1]), abs(rgb[2] - bg_rgb[2])) > 10

    vis_texts = sorted(
        t for t, fr, sr in texts
        if (fr is not None and _visible_vs_bg(fr)) or (sr is not None and _visible_vs_bg(sr))
    )

    grid = 16
    fg_pts: list[tuple[float, float]] = []
    occ: set[tuple[int, int]] = set()
    cell_rgb: dict[tuple[int, int], list[float]] = {}
    color_weights: dict[tuple[int, int, int], float] = {}
    total_cw = 0.0
    for e_pts, c_entries in prims:
        vis_c = [(rgb, w) for rgb, w in c_entries if _visible_vs_bg(rgb)]
        if not vis_c:
            continue
        p_w = sum(w for _, w in vis_c)
        pr_avg = sum(rgb[0] * w for rgb, w in vis_c) / p_w
        pg_avg = sum(rgb[1] * w for rgb, w in vis_c) / p_w
        pb_avg = sum(rgb[2] * w for rgb, w in vis_c) / p_w
        for rgb, w in vis_c:
            color_weights[rgb] = color_weights.get(rgb, 0.0) + w
            total_cw += w
        per_pt_w = p_w / len(e_pts)
        for x, y in e_pts:
            fg_pts.append((x, y))
            gx = min(grid - 1, max(0, int(((x - vx0) / vw) * grid)))
            gy = min(grid - 1, max(0, int(((y - vy0) / vh) * grid)))
            cell = (gx, gy)
            occ.add(cell)
            acc = cell_rgb.get(cell)
            if acc is None:
                cell_rgb[cell] = [pr_avg * per_pt_w, pg_avg * per_pt_w, pb_avg * per_pt_w, per_pt_w]
            else:
                acc[0] += pr_avg * per_pt_w
                acc[1] += pg_avg * per_pt_w
                acc[2] += pb_avg * per_pt_w
                acc[3] += per_pt_w

    if not fg_pts or total_cw <= 0.0:
        return None
    xmin = min(x for x, _ in fg_pts)
    xmax = max(x for x, _ in fg_pts)
    ymin = min(y for _, y in fg_pts)
    ymax = max(y for _, y in fg_pts)
    mean_rgb = (
        sum(rgb[0] * w for rgb, w in color_weights.items()) / total_cw,
        sum(rgb[1] * w for rgb, w in color_weights.items()) / total_cw,
        sum(rgb[2] * w for rgb, w in color_weights.items()) / total_cw,
    )
    major_colors = [rgb for rgb, w in color_weights.items() if (w / total_cw) >= 0.05]
    return {
        "width": w_attr,
        "height": h_attr,
        "viewBox": (round(vx0, 3), round(vy0, 3), round(vw, 3), round(vh, 3)),
        "bg_rgb": bg_rgb,
        "texts": vis_texts,
        "bbox": (xmin, ymin, xmax, ymax),
        "occ": occ,
        "cell_rgb": {c: (a[0] / a[3], a[1] / a[3], a[2] / a[3]) for c, a in cell_rgb.items()},
        "mean_rgb": mean_rgb,
        "colors": set(color_weights.keys()),
        "major_colors": major_colors,
    }


def _same_svg_mesh_render(pa: Path, pb: Path, gzipped: bool = False) -> bool:
    ba, bb = pa.read_bytes(), pb.read_bytes()
    if gzipped:
        ba_u, bb_u = _gunzip(ba), _gunzip(bb)
        if ba_u is None or bb_u is None:
            return False
        ba, bb = ba_u, bb_u
    sa = _parse_svg_scene_signature(ba)
    sb = _parse_svg_scene_signature(bb)
    if sa is None or sb is None:
        return False
    if sa["width"] != sb["width"] or sa["height"] != sb["height"] or sa["viewBox"] != sb["viewBox"]:
        return False
    if max(abs(sa["bg_rgb"][i] - sb["bg_rgb"][i]) for i in range(3)) > 15:
        return False
    if sa["texts"] != sb["texts"]:
        return False
    vw, vh = sa["viewBox"][2], sa["viewBox"][3]
    tol_x, tol_y = max(2.0, 0.03 * vw), max(2.0, 0.03 * vh)
    ba_bb, bb_bb = sa["bbox"], sb["bbox"]
    if (
        abs(ba_bb[0] - bb_bb[0]) > tol_x
        or abs(ba_bb[2] - bb_bb[2]) > tol_x
        or abs(ba_bb[1] - bb_bb[1]) > tol_y
        or abs(ba_bb[3] - bb_bb[3]) > tol_y
    ):
        return False
    union = sa["occ"] | sb["occ"]
    if not union:
        return False
    inter = sa["occ"] & sb["occ"]
    if (len(inter) / len(union)) < 0.70:
        return False
    # Compare global mean foreground RGB and major color palettes
    if max(abs(sa["mean_rgb"][i] - sb["mean_rgb"][i]) for i in range(3)) > 30.0:
        return False
    for c_ref in sa["major_colors"]:
        if not any(max(abs(c_ref[i] - c_cand[i]) for i in range(3)) <= 45 for c_cand in sb["colors"]):
            return False
    for c_cand in sb["major_colors"]:
        if not any(max(abs(c_cand[i] - c_ref[i]) for i in range(3)) <= 45 for c_ref in sa["colors"]):
            return False
    # Compare per-cell visible foreground RGB on shared occupied cells
    cell_errs: list[float] = []
    for cell in inter:
        ra, ga, ba_c = sa["cell_rgb"][cell]
        rb, gb, bb_c = sb["cell_rgb"][cell]
        err = (abs(ra - rb) + abs(ga - gb) + abs(ba_c - bb_c)) / 3.0
        cell_errs.append(err)
        if err > 55.0:
            return False
    if cell_errs and (sum(cell_errs) / len(cell_errs)) > 25.0:
        return False
    return True


def _infer_raw_yuv420_dims(y_plane: bytes, n_pix: int) -> tuple[int, int] | None:
    """Infer even (w, h) dimensions for headerless Gmsh planar YUV 4:2:0 (`gl2yuv.cpp`)
    from vertical luminance smoothness across candidate even factorizations of `n_pix`."""
    if n_pix < 16:
        return None
    cands: list[tuple[int, int]] = []
    limit = int(n_pix ** 0.5)
    for d in range(2, limit + 1, 2):
        if n_pix % d != 0:
            continue
        q = n_pix // d
        if q % 2 != 0:
            continue
        for w, h in ((q, d), (d, q)) if q != d else ((d, q),):
            if w >= 4 and h >= 4 and 0.25 <= (w / h) <= 4.0:
                cands.append((w, h))
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    best: tuple[float, float, int, int] | None = None
    for w, h in cands:
        row_step = max(1, (h - 1) // 24)
        col_step = max(1, w // 32)
        diff_sum = 0
        samples = 0
        for y in range(0, h - 1, row_step):
            off0 = y * w
            off1 = off0 + w
            for x in range(0, w, col_step):
                diff_sum += abs(y_plane[off0 + x] - y_plane[off1 + x])
                samples += 1
        score = diff_sum / max(1, samples)
        aspect_pen = abs((w / h) - 1.25)
        key = (score, aspect_pen, -w, -h)
        if best is None or key < best:
            best = key
    assert best is not None
    return -best[2], -best[3]


def _decode_yuv_to_rgba(
    data: bytes, dims: tuple[int, int] | None = None,
) -> tuple[bytes, int, int, bytes] | None:
    """Decode raw Gmsh planar YUV 4:2:0 (`gl2yuv.cpp`) or single-frame YUV4MPEG2 to 8-bit RGBA.
    Returns `(rgba_bytes, w, h, header_sig)` or None if malformed."""
    if not data:
        return None
    header_sig = b""
    subsampling = "420"
    payload = data
    w: int | None = None
    h: int | None = None
    if data.startswith(b"YUV4MPEG2"):
        nl = data.find(b"\n")
        if nl < 0:
            return None
        hdr = data[:nl]
        header_sig = hdr
        for tok in hdr.split()[1:]:
            if tok.startswith(b"W") and tok[1:].isdigit():
                w = int(tok[1:])
            elif tok.startswith(b"H") and tok[1:].isdigit():
                h = int(tok[1:])
            elif tok.startswith(b"C"):
                cs = tok[1:].decode("ascii", "replace")
                if cs.startswith("444"):
                    subsampling = "444"
                elif cs.startswith("422"):
                    subsampling = "422"
                elif cs.startswith("420"):
                    subsampling = "420"
                else:
                    return None
        if w is None or h is None or w <= 0 or h <= 0:
            return None
        frame_nl = data.find(b"\n", nl + 1)
        if frame_nl < 0 or not data[nl + 1:frame_nl].startswith(b"FRAME"):
            return None
        payload = data[frame_nl + 1:]
    else:
        if len(data) % 6 != 0:
            return None
        n_pix = (len(data) * 2) // 3
        if dims is not None:
            w, h = dims
            if w <= 0 or h <= 0 or w * h != n_pix or (w % 2) or (h % 2):
                return None
        else:
            inferred = _infer_raw_yuv420_dims(data[:n_pix], n_pix)
            if inferred is None:
                return None
            w, h = inferred

    if subsampling == "420":
        if (w % 2) or (h % 2):
            return None
        cw, ch = w // 2, h // 2
    elif subsampling == "422":
        if w % 2:
            return None
        cw, ch = w // 2, h
    else:
        cw, ch = w, h

    y_len = w * h
    c_len = cw * ch
    if len(payload) != y_len + 2 * c_len:
        return None
    y_buf = payload[:y_len]
    u_buf = payload[y_len:y_len + c_len]
    v_buf = payload[y_len + c_len:]

    try:
        import numpy as np
        y_arr = np.frombuffer(y_buf, dtype=np.uint8).reshape(h, w).astype(np.float32)
        u_arr = np.frombuffer(u_buf, dtype=np.uint8).reshape(ch, cw).astype(np.float32) - 128.0
        v_arr = np.frombuffer(v_buf, dtype=np.uint8).reshape(ch, cw).astype(np.float32) - 128.0
        if ch != h:
            u_arr = np.repeat(u_arr, 2, axis=0)
            v_arr = np.repeat(v_arr, 2, axis=0)
        if cw != w:
            u_arr = np.repeat(u_arr, 2, axis=1)
            v_arr = np.repeat(v_arr, 2, axis=1)
        r = np.clip(np.rint(y_arr + 1.402 * v_arr), 0, 255).astype(np.uint8)
        g = np.clip(np.rint(y_arr - 0.344136 * u_arr - 0.714136 * v_arr), 0, 255).astype(np.uint8)
        b = np.clip(np.rint(y_arr + 1.772 * u_arr), 0, 255).astype(np.uint8)
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[:, :, 0] = r
        rgba[:, :, 1] = g
        rgba[:, :, 2] = b
        rgba[:, :, 3] = 255
        return rgba.tobytes(), w, h, header_sig
    except ImportError:
        out = bytearray(w * h * 4)
        for row in range(h):
            crow = row // 2 if ch != h else row
            y_off = row * w
            c_off = crow * cw
            o_off = row * w * 4
            for col in range(w):
                ccol = col // 2 if cw != w else col
                yv = y_buf[y_off + col]
                uv = u_buf[c_off + ccol] - 128
                vv = v_buf[c_off + ccol] - 128
                r_i = int(round(yv + 1.402 * vv))
                g_i = int(round(yv - 0.344136 * uv - 0.714136 * vv))
                b_i = int(round(yv + 1.772 * uv))
                p = o_off + col * 4
                out[p] = 0 if r_i < 0 else (255 if r_i > 255 else r_i)
                out[p + 1] = 0 if g_i < 0 else (255 if g_i > 255 else g_i)
                out[p + 2] = 0 if b_i < 0 else (255 if b_i > 255 else b_i)
                out[p + 3] = 255
        return bytes(out), w, h, header_sig


def _same_yuv_mesh_render(pa: Path, pb: Path) -> bool:
    """Mesh-aware YUV / YUV4MPEG2 render comparison: enforces identical byte size and Y4M header
    (if present), decodes BT.601 planar YUV to RGBA, and delegates to `_compare_rgba_mesh_render`."""
    a, b = pa.read_bytes(), pb.read_bytes()
    if same_yuv(a, b):
        return True
    if not a or len(a) != len(b):
        return False
    if a.startswith(b"YUV4MPEG2") != b.startswith(b"YUV4MPEG2"):
        return False
    dec_a = _decode_yuv_to_rgba(a)
    if dec_a is None:
        return False
    raw_a, w, h, hdr_a = dec_a
    dec_b = _decode_yuv_to_rgba(b, dims=(w, h))
    if dec_b is None:
        return False
    raw_b, wb, hb, hdr_b = dec_b
    if w != wb or h != hb or hdr_a != hdr_b:
        return False
    return _compare_rgba_mesh_render(raw_a, raw_b, w, h, None)


def _same_ps_mesh_render(pa: Path, pb: Path, ext: str) -> bool:
    """Mesh-aware EPS / PS / EPSZ vector render comparison: validates gzip (for .epsz) and
    PostScript magic (`%!PS`), renders both via Ghostscript as INSPECT_UID, and compares pages
    with `_compare_rgba_mesh_render`."""
    ba, bb = pa.read_bytes(), pb.read_bytes()
    if ext == ".epsz":
        ba_u, bb_u = _gunzip(ba), _gunzip(bb)
        if ba_u is None or bb_u is None:
            return False
        ba, bb = ba_u, bb_u
    if not (ba.lstrip().startswith(b"%!PS") and bb.lstrip().startswith(b"%!PS")):
        return False
    is_eps = ext in (".eps", ".epsz")
    fname = "f.eps" if is_eps else "f.ps"
    try:
        with _Box({}) as box:
            for d, content in (("a", ba), ("b", bb)):
                ddir = Path(box.td) / d
                ddir.mkdir(parents=True, exist_ok=True)
                fp = ddir / fname
                fp.write_bytes(content)
                if box.root:
                    os.chown(ddir, INSPECT_UID, INSPECT_UID)
                    os.chown(fp, INSPECT_UID, INSPECT_UID)
            pages = []
            gs_cmd = ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE"]
            if is_eps:
                gs_cmd.append("-dEPSCrop")
            gs_cmd.extend(["-sDEVICE=png16m", "-r72", "-sOutputFile=p-%03d.png", fname])
            for d in ("a", "b"):
                box.run(gs_cmd, cwd=os.path.join(box.td, d), check=True)
                pages.append(sorted(x for x in os.listdir(os.path.join(box.td, d)) if x.startswith("p-")))
            if not pages[0] or pages[0] != pages[1]:
                return False
            for pg in pages[0]:
                la = box.run(["identify", "-format", "%w %h\n", f"a/{pg}"], text=True, check=True).stdout.strip().split()
                lb = box.run(["identify", "-format", "%w %h\n", f"b/{pg}"], text=True, check=True).stdout.strip().split()
                if len(la) != 2 or la != lb:
                    return False
                w, h = int(la[0]), int(la[1])
                box.run(["convert", f"a/{pg}", "-depth", "8", "rgba:a.rgba"], check=True)
                box.run(["convert", f"b/{pg}", "-depth", "8", "rgba:b.rgba"], check=True)
                raw_a = (Path(box.td) / "a.rgba").read_bytes()
                raw_b = (Path(box.td) / "b.rgba").read_bytes()
                if not _compare_rgba_mesh_render(raw_a, raw_b, w, h, None):
                    return False
            return True
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return False


_PGF_COLOR_RX = re.compile(
    r"\\definecolor\{([^}]+)\}\{rgb\}\{\s*([-+]?\d*\.?\d+)\s*,\s*([-+]?\d*\.?\d+)\s*,\s*([-+]?\d*\.?\d+)\s*\}"
)
_PGF_PT_RX = re.compile(r"\\pgfpoint\{\s*([-+]?\d*\.?\d+)pt\s*\}\{\s*([-+]?\d*\.?\d+)pt\s*\}")
_PGF_TEXT_RX = re.compile(r"\\pgftext(?:\[[^\]]*\])?\{(.*)\}")
_PGF_USEPATH_RX = re.compile(r"\\pgfusepath\{([^}]*)\}")
_PGF_PAINT_OPS = frozenset({"fill", "stroke", "draw"})


def _parse_pgf_scene_signature(data: bytes) -> dict | None:
    """Parse a GL2PS PGF vector render (`\\begin{pgfpicture}...\\end{pgfpicture}`) into a
    geometric + color + label scene signature analogous to `_parse_svg_scene_signature`."""
    try:
        text = data.decode("utf-8", "replace")
    except Exception:
        return None
    if "\\begin{pgfpicture}" not in text or "\\end{pgfpicture}" not in text:
        return None
    cur_rgb = (0, 0, 0)
    bg_rgb = (255, 255, 255)
    canvas_bb: tuple[float, float, float, float] | None = None
    texts: list[tuple[str, tuple[int, int, int]]] = []
    prims: list[tuple[list[tuple[float, float]], tuple[int, int, int]]] = []
    cur_pts: list[tuple[float, float]] = []

    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("%"):
            continue
        cm = _PGF_COLOR_RX.search(s)
        if cm:
            r = max(0, min(255, int(round(float(cm.group(2)) * 255.0))))
            g = max(0, min(255, int(round(float(cm.group(3)) * 255.0))))
            b = max(0, min(255, int(round(float(cm.group(4)) * 255.0))))
            cur_rgb = (r, g, b)
            continue
        if "\\pgfpathrectanglecorners" in s:
            pts = [(float(m.group(1)), float(m.group(2))) for m in _PGF_PT_RX.finditer(s)]
            if len(pts) >= 2:
                x0, x1 = min(pts[0][0], pts[1][0]), max(pts[0][0], pts[1][0])
                y0, y1 = min(pts[0][1], pts[1][1]), max(pts[0][1], pts[1][1])
                if canvas_bb is None:
                    canvas_bb = (x0, y0, x1, y1)
                    bg_rgb = cur_rgb
                else:
                    cur_pts.extend(pts)
            continue
        tm = _PGF_TEXT_RX.search(s)
        if tm:
            lbl = tm.group(1).strip()
            if lbl:
                texts.append((lbl, cur_rgb))
            continue
        pts = [(float(m.group(1)), float(m.group(2))) for m in _PGF_PT_RX.finditer(s)]
        if pts:
            cur_pts.extend(pts)
        um = _PGF_USEPATH_RX.search(s)
        if um:
            ops = {tok.strip().lower() for tok in um.group(1).split(",") if tok.strip()}
            if cur_pts and (ops & _PGF_PAINT_OPS):
                prims.append((cur_pts, cur_rgb))
            cur_pts = []

    def _visible_vs_bg(rgb: tuple[int, int, int]) -> bool:
        return max(abs(rgb[0] - bg_rgb[0]), abs(rgb[1] - bg_rgb[1]), abs(rgb[2] - bg_rgb[2])) > 10

    vis_texts = sorted(t for t, rgb in texts if _visible_vs_bg(rgb))
    vis_prims = [(pts, rgb) for pts, rgb in prims if _visible_vs_bg(rgb)]
    if not vis_prims:
        return None
    all_pts = [p for pts, _ in vis_prims for p in pts]
    xmin = min(x for x, _ in all_pts)
    xmax = max(x for x, _ in all_pts)
    ymin = min(y for _, y in all_pts)
    ymax = max(y for _, y in all_pts)
    if canvas_bb is not None:
        vx0, vy0, vx1, vy1 = canvas_bb
    else:
        vx0, vy0, vx1, vy1 = xmin, ymin, xmax, ymax
    vw = max(1e-6, vx1 - vx0)
    vh = max(1e-6, vy1 - vy0)

    grid = 16
    occ: set[tuple[int, int]] = set()
    cell_rgb: dict[tuple[int, int], list[float]] = {}
    color_weights: dict[tuple[int, int, int], float] = {}
    total_cw = 0.0
    for pts, rgb in vis_prims:
        perim = 1.0
        if len(pts) >= 2:
            perim = max(
                1.0,
                sum(((pts[k + 1][0] - pts[k][0]) ** 2 + (pts[k + 1][1] - pts[k][1]) ** 2) ** 0.5 for k in range(len(pts) - 1)),
            )
        color_weights[rgb] = color_weights.get(rgb, 0.0) + perim
        total_cw += perim
        per_pt_w = perim / len(pts)
        for x, y in pts:
            gx = min(grid - 1, max(0, int(((x - vx0) / vw) * grid)))
            gy = min(grid - 1, max(0, int(((y - vy0) / vh) * grid)))
            cell = (gx, gy)
            occ.add(cell)
            acc = cell_rgb.get(cell)
            if acc is None:
                cell_rgb[cell] = [rgb[0] * per_pt_w, rgb[1] * per_pt_w, rgb[2] * per_pt_w, per_pt_w]
            else:
                acc[0] += rgb[0] * per_pt_w
                acc[1] += rgb[1] * per_pt_w
                acc[2] += rgb[2] * per_pt_w
                acc[3] += per_pt_w

    mean_rgb = (
        sum(rgb[0] * w for rgb, w in color_weights.items()) / total_cw,
        sum(rgb[1] * w for rgb, w in color_weights.items()) / total_cw,
        sum(rgb[2] * w for rgb, w in color_weights.items()) / total_cw,
    )
    major_colors = [rgb for rgb, w in color_weights.items() if (w / total_cw) >= 0.05]
    return {
        "canvas": (round(vx0, 3), round(vy0, 3), round(vw, 3), round(vh, 3)),
        "bg_rgb": bg_rgb,
        "texts": vis_texts,
        "bbox": (xmin, ymin, xmax, ymax),
        "occ": occ,
        "cell_rgb": {c: (a[0] / a[3], a[1] / a[3], a[2] / a[3]) for c, a in cell_rgb.items()},
        "mean_rgb": mean_rgb,
        "colors": set(color_weights.keys()),
        "major_colors": major_colors,
    }


def _same_pgf_mesh_render(pa: Path, pb: Path) -> bool:
    sa = _parse_pgf_scene_signature(pa.read_bytes())
    sb = _parse_pgf_scene_signature(pb.read_bytes())
    if sa is None or sb is None:
        return False
    if sa["canvas"] != sb["canvas"]:
        return False
    if max(abs(sa["bg_rgb"][i] - sb["bg_rgb"][i]) for i in range(3)) > 15:
        return False
    if sa["texts"] != sb["texts"]:
        return False
    vw, vh = sa["canvas"][2], sa["canvas"][3]
    tol_x, tol_y = max(2.0, 0.03 * vw), max(2.0, 0.03 * vh)
    ba_bb, bb_bb = sa["bbox"], sb["bbox"]
    if (
        abs(ba_bb[0] - bb_bb[0]) > tol_x
        or abs(ba_bb[2] - bb_bb[2]) > tol_x
        or abs(ba_bb[1] - bb_bb[1]) > tol_y
        or abs(ba_bb[3] - bb_bb[3]) > tol_y
    ):
        return False
    union = sa["occ"] | sb["occ"]
    if not union:
        return False
    inter = sa["occ"] & sb["occ"]
    if (len(inter) / len(union)) < 0.70:
        return False
    if max(abs(sa["mean_rgb"][i] - sb["mean_rgb"][i]) for i in range(3)) > 30.0:
        return False
    for c_ref in sa["major_colors"]:
        if not any(max(abs(c_ref[i] - c_cand[i]) for i in range(3)) <= 45 for c_cand in sb["colors"]):
            return False
    for c_cand in sb["major_colors"]:
        if not any(max(abs(c_cand[i] - c_ref[i]) for i in range(3)) <= 45 for c_ref in sa["colors"]):
            return False
    cell_errs: list[float] = []
    for cell in inter:
        ra, ga, ba_c = sa["cell_rgb"][cell]
        rb, gb, bb_c = sb["cell_rgb"][cell]
        err = (abs(ra - rb) + abs(ga - gb) + abs(ba_c - bb_c)) / 3.0
        cell_errs.append(err)
        if err > 55.0:
            return False
    if cell_errs and (sum(cell_errs) / len(cell_errs)) > 25.0:
        return False
    return True


def same_mesh_render_image(pa: Path, pb: Path, ext: str = "") -> bool:
    """Compare two raster or vector renders of a freshly generated unstructured mesh, tolerating
    interior triangulation edge differences inside the OpenGL viewport while keeping image/vector
    format, dimensions, labels, surrounding GUI chrome, silhouette, bounding box, and colors strict."""
    ext = (ext or Path(pa).suffix or Path(pb).suffix).lower()
    if ext == ".yuv":
        return _same_yuv_mesh_render(pa, pb)
    if ext in (".svg", ".svgz"):
        if same_file(pa.name, pa, pb):
            return True
        return _same_svg_mesh_render(pa, pb, gzipped=(ext == ".svgz"))
    if ext == ".pgf":
        if same_file(pa.name, pa, pb):
            return True
        return _same_pgf_mesh_render(pa, pb)
    if ext in (".eps", ".ps", ".epsz"):
        if same_file(pa.name, pa, pb):
            return True
        return _same_ps_mesh_render(pa, pb, ext)
    if ext == ".pdf":
        if same_pdf(pa, pb):
            return True
        try:
            with _Box({"a/f.pdf": pa, "b/f.pdf": pb}) as box:
                pages = []
                for d in ("a", "b"):
                    box.run(
                        ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                         "-sOutputFile=p-%03d.png", "f.pdf"],
                        cwd=os.path.join(box.td, d), check=True,
                    )
                    pages.append(sorted(x for x in os.listdir(os.path.join(box.td, d)) if x.startswith("p-")))
                if not pages[0] or pages[0] != pages[1]:
                    return False
                for pg in pages[0]:
                    la = box.run(["identify", "-format", "%w %h\n", f"a/{pg}"], text=True, check=True).stdout.strip().split()
                    lb = box.run(["identify", "-format", "%w %h\n", f"b/{pg}"], text=True, check=True).stdout.strip().split()
                    if len(la) != 2 or la != lb:
                        return False
                    w, h = int(la[0]), int(la[1])
                    box.run(["convert", f"a/{pg}", "-depth", "8", "rgba:a.rgba"], check=True)
                    box.run(["convert", f"b/{pg}", "-depth", "8", "rgba:b.rgba"], check=True)
                    raw_a = (Path(box.td) / "a.rgba").read_bytes()
                    raw_b = (Path(box.td) / "b.rgba").read_bytes()
                    if not _compare_rgba_mesh_render(raw_a, raw_b, w, h, None):
                        return False
                return True
        except (subprocess.SubprocessError, OSError, ValueError, IndexError):
            return False
    if same_image(pa, pb, ext=ext):
        return True
    blank = Path(pa).name.startswith("shot_")
    try:
        with _Box({f"a{ext}": pa, f"b{ext}": pb}) as box:
            fa, fb = f"a{ext}", f"b{ext}"
            lines_a = box.run(["identify", "-format", "%m %w %h\n", fa], text=True, check=True).stdout.strip().splitlines()
            lines_b = box.run(["identify", "-format", "%m %w %h\n", fb], text=True, check=True).stdout.strip().splitlines()
            meta_a = _parse_identify_fmt_size(lines_a)
            meta_b = _parse_identify_fmt_size(lines_b)
            if not meta_a or meta_a != meta_b or len(meta_a) != 1:
                return False
            expected_fmts = _EXT_EXPECTED_FMT.get(ext)
            if expected_fmts is not None and meta_a[0][0] not in expected_fmts:
                return False
            w, h = int(meta_a[0][1]), int(meta_a[0][2])
            _norm_img_in(box, fa, "na.png", blank)
            _norm_img_in(box, fb, "nb.png", blank)
            box.run(["convert", "na.png", "-depth", "8", "rgba:a.rgba"], check=True)
            box.run(["convert", "nb.png", "-depth", "8", "rgba:b.rgba"], check=True)
            raw_a = (Path(box.td) / "a.rgba").read_bytes()
            raw_b = (Path(box.td) / "b.rgba").read_bytes()
            # For whole-screen 1600x1000 GUI shots (`shot_*.png`), restrict tolerance strictly to
            # the default 800x650 main window's OpenGL graphics viewport at (255, 80)..(848, 670).
            viewport = (255, 80, 848, 670) if (blank and w >= 1000 and h >= 720) else None
            return _compare_rgba_mesh_render(raw_a, raw_b, w, h, viewport)
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return False


def same_yuv(a: bytes, b: bytes) -> bool:
    """Raw YUV or YUV4MPEG2 comparison: same size (and Y4M header), at most PIXEL_SHARE of
    samples differing by more than 2% of 255 (5 levels)."""
    if a == b:
        return True
    if not a or len(a) != len(b):
        return False
    if a.startswith(b"YUV4MPEG2") or b.startswith(b"YUV4MPEG2"):
        ka, kb = a.find(b"\n"), b.find(b"\n")
        if ka < 0 or ka != kb or a[:ka] != b[:kb]:
            return False
    max_diff = int(PIXEL_SHARE * len(a))
    diff = 0
    for x, y in zip(a, b):
        if x != y and abs(x - y) > 5:
            diff += 1
            if diff > max_diff:
                return False
    return True


def same_pdf(pa: Path, pb: Path) -> bool:
    """PDFs (which carry creation dates and compressed streams): rendered by Ghostscript at
    72 dpi, same number of pages, each page compared as an image."""
    try:
        with _Box({"a/f.pdf": pa, "b/f.pdf": pb}) as box:
            pages = []
            for d in ("a", "b"):
                box.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                         "-sOutputFile=p-%03d.png", "f.pdf"], cwd=os.path.join(box.td, d), check=True)
                pages.append(sorted(x for x in os.listdir(os.path.join(box.td, d)) if x.startswith("p-")))
            if not pages[0] or pages[0] != pages[1]:
                return False
            for pg in pages[0]:
                r = _ae_in(box, f"a/{pg}", f"b/{pg}", False)
                if r is None or r[0] > PIXEL_SHARE * r[1]:
                    return False
            return True
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return False


def _gunzip(data: bytes) -> bytes | None:
    import zlib
    if not data:
        return None
    chunks: list[bytes] = []
    total = 0
    rem = data
    try:
        while rem:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            budget = MAX_EXPANDED - total + 1
            part = d.decompress(rem, budget)
            total += len(part)
            if total > MAX_EXPANDED or d.unconsumed_tail or not d.eof:
                return None   # cut short (no trailer) or over MAX_EXPANDED
            chunks.append(part)
            tail = d.flush(MAX_EXPANDED - total + 1)
            total += len(tail)
            if total > MAX_EXPANDED:
                return None
            if tail:
                chunks.append(tail)
            rem = d.unused_data
        return b"".join(chunks)
    except zlib.error:
        return None


def hdf5_dumps(pa: Path, pb: Path) -> tuple[list[int], list[bytes]]:
    """h5dump's exit codes and masked text dumps of two HDF5 files (read as INSPECT_UID)."""
    with _Box({"a/f": pa, "b/f": pb}) as box:
        rcs, dumps = [], []
        for d in ("a", "b"):
            r = box.run(["h5dump", "f"], cwd=os.path.join(box.td, d))
            rcs.append(r.returncode if len(r.stdout) <= MAX_EXPANDED else -1)
            dumps.append(mask(r.stdout) if rcs[-1] == 0 else r.stderr[-2000:])
    return rcs, dumps


def same_hdf5(pa: Path, pb: Path) -> bool:
    """CGNS/MED (HDF5 files whose bytes change on every write): compared through h5dump's text
    dump of their groups, attributes and data, read by the HDF5 tools, not by Gmsh."""
    try:
        rcs, dumps = hdf5_dumps(pa, pb)
    except (subprocess.SubprocessError, OSError):
        return False
    if rcs != [0, 0]:
        return False
    return dumps[0] == dumps[1] or (max(map(len, dumps)) <= NUMERIC_MAX and numbers_close(*dumps))


def _same_bytes_stream(pa: Path, pb: Path) -> bool:
    with pa.open("rb") as fa, pb.open("rb") as fb:
        while True:
            ca, cb = fa.read(1 << 20), fb.read(1 << 20)
            if ca != cb:
                return False
            if not ca:
                return True


def same_file(name: str, pa: Path, pb: Path) -> bool:
    sa, sb = pa.stat().st_size, pb.stat().st_size
    if sa > MAX_EXPANDED or sb > MAX_EXPANDED:
        return sa == sb and _same_bytes_stream(pa, pb)
    a, b = pa.read_bytes(), pb.read_bytes()
    if a == b:
        return True
    if name in ("<deleted>", "<gmsh_rcs>"):
        return False
    ext = Path(name).suffix.lower()
    if ext == ".yuv":
        return same_yuv(a, b)
    if ext in IMG_EXT:
        return same_image(pa, pb, ext=ext)
    if ext == ".pdf":
        return same_pdf(pa, pb)
    if ext in HDF5_EXT:
        return same_hdf5(pa, pb)
    if ext in GZ_EXT:
        a, b = _gunzip(a), _gunzip(b)
        if a is None or b is None:
            return False
        if a == b:
            return True
    if ext == ".db":
        return onelab_db_close(a, b)
    if name != "<log>" and (BINARY.search(a) or BINARY.search(b)):
        # a binary file (meshes written with -bin) is never masked as text
        return ext in BINARY_FORMATS and BINARY_FORMATS[ext](a, b)
    if name == "<log>" or is_text(name, a):
        ma, mb = mask(a), mask(b)
        if ma == mb:
            return True
        if max(len(ma), len(mb)) <= NUMERIC_MAX and numbers_close(ma, mb):
            return _mesh_integer_fields_exact(name, ma, mb)
        return False
    return False


try:
    from mesh_equiv import (  # noqa: F401
        allows_mesh_equivalence,
        allows_mesh_render_equivalence,
        mesh_equivalent,
        mesh_gen_log_equivalent,
    )
except ImportError:
    from .mesh_equiv import (  # noqa: F401
        allows_mesh_equivalence,
        allows_mesh_render_equivalence,
        mesh_equivalent,
        mesh_gen_log_equivalent,
    )

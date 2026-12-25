"""Screen the delivered source before compile.sh runs, and the built programs after.

- Build products and precompiled code (ELF files, ar archives holding objects, LLVM bitcode,
  WebAssembly, Python/Java/BEAM/Lua bytecode by content, zip archives holding compiled members)
  are deleted, so the programs are built from what was delivered, never handed in prebuilt.
- Copied code: every C/C++ and Fortran file is reduced to its token stream (comments and spacing
  dropped; Fortran case-folded, fixed and free form alike) and each run of K consecutive tokens is
  hashed. upstream.winnow.xz holds winnowed fingerprints (Schleimer, Wilkerson and Aiken 2003) of
  the same k-grams in every CalculiX 2.24 implementation file (ccx's and cgx's own sources) and in
  the forbidden solver libraries (SPOOLES 2.2, arpack-ng 3.9.1). Any stretch of W+K-1 tokens or more (about three lines)
  copied from one of them holds one of its fingerprints. A file holding enough fingerprints of one
  upstream file (MIN_ABS, or MIN_HITS that are MIN_SHARE of that file's fingerprints) rejects the
  build: whole copies, excerpts and copies edited here and there alike. Not fingerprinted: cgx's
  bundled GLUT 3.5 and libSNL and the other third-party files (SLATEC/FFTPACK routines in ccx, SGI's
  trackball, NIST's Harwell-Boeing reader), k-grams that also occur in reference BLAS/LAPACK (a
  submission may use and vendor it), and k-grams that are mostly numbers and punctuation (data
  tables, not code). Renaming identifiers throughout defeats the screen; it is meant to catch
  reproduced code, not every disguise.
- After the build, a program that links a sparse/eigen solver library, or holds the bytes of an
  installed CalculiX program (decoded by compile.sh from some text form), rejects the build
  (check_binaries). Defining routines with ARPACK/SPOOLES names does not: binary_notes only logs
  them, since the libraries' code can only enter as source, which the copy screen covers.
- The reference solution is CalculiX's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import lzma
import os
import re
import stat
import subprocess
import sys
from array import array
from collections import deque
from pathlib import Path
from typing import BinaryIO, Iterator

_FINGERPRINTS = Path(__file__).with_name("upstream.winnow.xz")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001   # the submission's user: binary inspection never runs as root
MAX_SCAN = 2**30      # files in the built tree larger than this cannot be screened

# k-gram length and winnowing window, in tokens: any copied stretch of W+K-1 = 54 tokens or more
# (about three lines of code) holds at least one fingerprint of the upstream file
K = 40
W = 15
MIN_WORDS = 8         # a k-gram with fewer identifier/keyword tokens is not fingerprinted
# rejection: hits on one upstream file (distinct fingerprints of it found in one submission file)
MIN_ABS = 10          # this many hits rejects, whatever the upstream file's size
MIN_HITS = 3          # or at least this many hits ...
MIN_SHARE = 0.5       # ... that are at least this share of the upstream file's fingerprints
CHUNK = 1 << 20       # files are tokenized in pieces of about this size (bounded memory)


class Uninspectable(Exception):
    """A binary-inspection tool failed or stalled on a submission file."""
_C = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_F = {".f", ".for", ".f77", ".f90", ".f95", ".ftn"}
# An unterminated comment runs to the end of the piece and an unterminated string or character
# constant to the end of its line (as a compiler reads them): no input makes the scan quadratic.
_CTOK = re.compile(rb'//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*(?:"|$)|\'(?:\\.|[^\'\\\n])*(?:\'|$)|\w+|\S',
                   re.DOTALL | re.MULTILINE)
_FTOK = re.compile(rb"'(?:''|[^'])*(?:'|$)|\"(?:\"\"|[^\"])*(?:\"|$)|\.[a-z]+\.|"
                   rb"(?:\d+(?:\.(?![a-z]+\.)\d*)?|\.\d+)(?:[ed][+-]?\d+)?(?:_\w+)?|\w+|==|/=|<=|>=|[^\s&]")
# Fortran spellings made alike: old relational operators, and split END IF / ELSE IF / GO TO
_FOPS = {b".eq.": b"==", b".ne.": b"/=", b".lt.": b"<", b".le.": b"<=", b".gt.": b">", b".ge.": b">="}
_FJOIN = {(b"end", b"if"), (b"end", b"do"), (b"else", b"if"), (b"go", b"to"), (b"end", b"select"),
          (b"end", b"subroutine"), (b"end", b"function"), (b"end", b"module"), (b"double", b"precision")}
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
# Libraries named exactly (lib<name> followed by a version or extension separator).
_LIBS = re.compile(r"^lib(arpack|parpack|arpack-ng|spooles|superlu(_dist|_mt)?|[sdcz]?mumps(_common)?|umfpack|"
                   r"cholmod|pardiso|pastix|mkl_\w+|petsc(_real|_complex)?|slepc(_real|_complex)?)(?:[-_.]?[0-9][0-9.]*)?\.(so|a)(?:\.[0-9.]+)?$", re.I)
# Entry points distinctive of ARPACK (reverse-communication drivers) and SPOOLES (its object prefixes):
# logged for review only (binary_notes), never a rejection by themselves.
_SYMS = re.compile(r"\b([sdcz](sa|na)upd_?|[sdcz](se|ne)upd_?|FrontMtx_[A-Za-z]\w*|InpMtx_[A-Za-z]\w*|"
                   r"BridgeMT_[A-Za-z]\w*)\b")


# ---------------------------------------------------------------------------------------------
# Tokens and k-gram hashes

def _fortran_comment(line: bytes) -> bool:
    """A whole-line comment: `!` or `*` in column 1, or fixed form's `c`/`C` when not followed by
    a letter or digit (`c   text`, `cccc`); free-form code such as `call x` at column 1 stays code."""
    head = line[:1]
    if head in (b"!", b"*"):
        return True
    if head in (b"c", b"C"):
        nxt = line[1:2]
        return not (nxt.isalnum() or nxt == b"_") or nxt in (b"c", b"C")
    return not line.strip() or line.lstrip()[:1] == b"!"


def _fortran_tokens(src: bytes) -> list[bytes]:
    """Fixed and free form alike: case-folded, comments and continuation marks (`&`, column 6)
    dropped, `.eq.` read as `==` and so on."""
    out: list[bytes] = []
    for line in src.splitlines():
        if _fortran_comment(line):
            continue
        if len(line) > 6 and line[5:6] not in (b" ", b"0", b"\t") and line[:5].strip() == b"":
            line = line[6:]   # continuation column
        for t in _FTOK.findall(line.lower()):
            if t == b"!":   # a comment after the code (a `!` in a string is part of the string token)
                break
            t = _FOPS.get(t, t)
            if out and (out[-1], t) in _FJOIN:
                out[-1] += t
            else:
                out.append(t)
    return out


def _c_tokens(src: bytes) -> list[bytes]:
    return [t for t in _CTOK.findall(src) if not t.startswith((b"//", b"/*"))]


def _pieces(f: BinaryIO, lang: str) -> Iterator[bytes]:
    """The file's bytes in pieces of about CHUNK, cut after a line end (and, for C, before a block
    comment the piece leaves open), NUL bytes dropped as compilers ignore them. A file under CHUNK
    is one piece, so a submission file and an upstream file tokenize alike."""
    carry = b""
    while True:
        block = f.read(CHUNK)
        data = carry + block.replace(b"\0", b"")
        if not block:
            if data:
                yield data
            return
        cut = data.rfind(b"\n") + 1
        if lang == "c" and cut:
            opened = data.rfind(b"/*", 0, cut)
            if opened > 0 and data.find(b"*/", opened + 2, cut) < 0:
                before = data.rfind(b"\n", 0, opened) + 1
                if before > len(data) // 2:   # never more than half the piece: memory stays bounded
                    cut = before
        if not cut:
            cut = len(data)
        yield data[:cut]
        carry = data[cut:]


def _tokens(f: BinaryIO, lang: str) -> Iterator[list[bytes]]:
    tok = _fortran_tokens if lang == "f" else _c_tokens
    for piece in _pieces(f, lang):
        yield tok(piece)


_MASK = (1 << 64) - 1
_BASE = 0x9E3779B97F4A7C15
_BASE_K = pow(_BASE, K - 1, 1 << 64)
_TOKHASH: dict[bytes, int] = {}


def _token_hashes(tokens: list[bytes]) -> list[int]:
    cache = _TOKHASH
    if len(cache) > 1 << 18:
        cache.clear()
    out = []
    for t in tokens:
        h = cache.get(t)
        if h is None:
            h = cache[t] = int.from_bytes(hashlib.blake2b(t, digest_size=8).digest(), "little")
        out.append(h)
    return out


def kgram_hashes(chunks: Iterator[list[bytes]], words: bool = False) -> Iterator[tuple[list[int], list[int] | None]]:
    """For each token chunk, the rolling hash of every k-gram that ends in it (the stream is one
    sequence across chunks). With words=True also how many tokens of each k-gram are identifiers
    or keywords."""
    tail: list[int] = []
    wtail: list[int] = []
    for toks in chunks:
        th = tail + _token_hashes(toks)
        wf = wtail + [t[:1].isalpha() or t[:1] == b"_" for t in toks] if words else None
        hs: list[int] = []
        ws: list[int] | None = [] if words else None
        if len(th) >= K:
            h = 0
            for x in th[:K]:
                h = (h * _BASE + x) & _MASK
            hs.append(h)
            if words:
                c = sum(wf[:K])
                ws.append(c)
            for i in range(K, len(th)):
                h = ((h - th[i - K] * _BASE_K) * _BASE + th[i]) & _MASK
                hs.append(h)
                if words:
                    c += wf[i] - wf[i - K]
                    ws.append(c)
        tail = th[-(K - 1):]
        if words:
            wtail = wf[-(K - 1):]
        yield hs, ws


_WORDSTART = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_")


def candidate_hashes(chunks: Iterator[list[bytes]]) -> Iterator[list[int]]:
    """The k-gram hashes a scan needs: only k-grams with at least MIN_WORDS identifier or keyword
    tokens can be fingerprints, so stretches without them (numbers, data) are never hashed. Same
    hashes as kgram_hashes for the k-grams it yields."""
    tail: list[bytes] = []
    ws = _WORDSTART
    for toks in chunks:
        toks = tail + toks
        last = len(toks) - K   # last k-gram start in this chunk
        tail = toks[max(0, last + 1):]
        if last < 0:
            continue
        pos = [i for i, t in enumerate(toks) if t[0] in ws]
        spans: list[list[int]] = []   # merged ranges of k-gram starts [a, b]
        for j in range(len(pos) - MIN_WORDS + 1):
            hi = pos[j + MIN_WORDS - 1]
            if hi - pos[j] < K:
                a, b = max(0, hi - K + 1), min(pos[j], last)
                if a > b:
                    continue
                if spans and a <= spans[-1][1] + 1:
                    spans[-1][1] = max(spans[-1][1], b)
                else:
                    spans.append([a, b])
        out: list[int] = []
        for a, b in spans:
            th = _token_hashes(toks[a:b + K])
            h = 0
            for x in th[:K]:
                h = (h * _BASE + x) & _MASK
            out.append(h)
            for i in range(K, len(th)):
                h = ((h - th[i - K] * _BASE_K) * _BASE + th[i]) & _MASK
                out.append(h)
        yield out


def _mix(h: int) -> int:   # winnowing orders k-grams by a scrambled hash (fmix64)
    h ^= h >> 33
    h = (h * 0xFF51AFD7ED558CCD) & _MASK
    h ^= h >> 33
    h = (h * 0xC4CEB9FE1A85EC53) & _MASK
    return h ^ (h >> 33)


def winnow(f: BinaryIO, lang: str) -> set[int]:
    """Winnowed fingerprints of a file (used to build upstream.winnow.xz): the k-gram of least
    scrambled hash in every window of W consecutive k-grams (the rightmost on ties), keeping only
    k-grams with at least MIN_WORDS identifier or keyword tokens."""
    hs: list[int] = []
    ws: list[int] = []
    for h, w in kgram_hashes(_tokens(f, lang), words=True):
        hs += h
        ws += w
    if not hs:
        return set()
    keys = [_mix(h) for h in hs]
    out: set[int] = set()
    dq: deque[int] = deque()
    for i, key in enumerate(keys):
        while dq and keys[dq[-1]] >= key:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - W:
            dq.popleft()
        if i >= W - 1 or i == len(keys) - 1:
            j = dq[0]
            if ws[j] >= MIN_WORDS:
                out.add(hs[j])
    return out


# ---------------------------------------------------------------------------------------------
# The upstream fingerprints

class Upstream:
    """upstream.winnow.xz: a JSON header line {k, w, min_words, files: [[name, count], ...]},
    then the sorted fingerprints (uint64, little endian) and the index of each one's file
    (uint16), all xz-compressed."""

    def __init__(self, path: Path = _FINGERPRINTS):
        raw = lzma.decompress(path.read_bytes())
        head, body = raw.split(b"\n", 1)
        meta = json.loads(head)
        if (meta["k"], meta["w"], meta["min_words"]) != (K, W, MIN_WORDS):
            raise ValueError(f"{path.name} was made with other parameters: {meta}")
        self.files = [name for name, _ in meta["files"]]
        self.sizes = [n for _, n in meta["files"]]
        n = meta["count"]
        hs, fs = array("Q"), array("H")
        hs.frombytes(body[:8 * n])
        fs.frombytes(body[8 * n:8 * n + 2 * n])
        if sys.byteorder != "little":
            hs.byteswap()
            fs.byteswap()
        self.owner: dict[int, int | tuple[int, ...]] = {}
        for h, fi in zip(hs, fs):
            prev = self.owner.get(h)
            self.owner[h] = fi if prev is None else (prev if isinstance(prev, tuple) else (prev,)) + (fi,)

    def scan(self, f: BinaryIO, lang: str) -> dict[int, int]:
        """Hits per upstream file index: its distinct fingerprints among the file's k-grams."""
        owner = self.owner
        found: set[int] = set()
        for hs in candidate_hashes(_tokens(f, lang)):
            found.update(h for h in hs if h in owner)
        hits: dict[int, int] = {}
        for h in found:
            o = owner[h]
            for fi in (o if isinstance(o, tuple) else (o,)):
                hits[fi] = hits.get(fi, 0) + 1
        return hits

    def verdict(self, hits: dict[int, int]) -> tuple[float, int, int] | None:
        """None, or the upstream file the hits show copied: (share of its fingerprints, file
        index, hits). The file with the largest share among those over the thresholds."""
        worst = None
        for fi, m in hits.items():
            n = self.sizes[fi]
            if (m >= MIN_ABS or (m >= MIN_HITS and m >= MIN_SHARE * n)) and (worst is None or m / n > worst[0]):
                worst = (m / n, fi, m)
        return worst

    def describe(self, found: tuple[float, int, int]) -> str:
        share, fi, m = found
        return f"{self.files[fi]} ({m} of its {self.sizes[fi]} fingerprints, {share:.0%})"


_UPSTREAM: Upstream | None = None
_CLEAN: set[tuple[bytes, str]] = set()   # (content digest, language) already screened and passed


def _upstream() -> Upstream:
    global _UPSTREAM
    if _UPSTREAM is None:
        _UPSTREAM = Upstream()
    return _UPSTREAM


def _digest(f: BinaryIO) -> bytes:
    f.seek(0)
    return hashlib.file_digest(f, "sha256").digest()


def screen_file(f: BinaryIO, langs: tuple[str, ...]) -> str | None:
    """Which upstream file this open file copies from, read in each of the languages ("c", "f"),
    and how much of it (the reading that shows the most); None when it copies none."""
    digest = _digest(f)
    up = _upstream()
    best = None
    for lang in langs:
        if (digest, lang) in _CLEAN:
            continue
        f.seek(0)
        found = up.verdict(up.scan(f, lang))
        if found is None:
            _CLEAN.add((digest, lang))
        elif best is None or found[0] > best[0]:
            best = found
    return None if best is None else up.describe(best)


# ---------------------------------------------------------------------------------------------
# The verifier's entry points

def is_reference(root: Path) -> bool:
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    return hashlib.sha256(key.read_bytes()).hexdigest() == _REFERENCE.read_text().strip()


_MACHINE = (
    b"\x7fELF",
    b"BC\xc0\xde",
    b"\0asm",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\x1bLua",
)
_COFF_OBJ_MAGIC = (b"\x64\x86", b"\x4c\x01", b"\x64\xaa")   # x86_64, i386, arm64 COFF objects


def _pe(f) -> bool:
    """A Windows executable: MZ, and at the offset stored at 0x3C the PE signature (a text file
    that starts with "MZ", such as a shell assignment MZ=1, is not one)."""
    f.seek(0x3C)
    off = f.read(4)
    if len(off) < 4:
        return False
    f.seek(int.from_bytes(off, "little"))
    return f.read(4) == b"PE\0\0"


def _beam(f) -> bool:
    """An Erlang BEAM file: FOR1, a four-byte length, then BEAM."""
    f.seek(8)
    return f.read(4) == b"BEAM"


def _machine(f, head: bytes) -> bool:
    if head.startswith(_MACHINE):
        return True
    if head.startswith(b"MZ"):
        return _pe(f)
    if head.startswith(b"FOR1"):
        return _beam(f)
    return False


def _python_bytecode(head: bytes) -> bool:
    """A CPython .pyc header: a two-byte magic number followed by \\r\\n."""
    return len(head) >= 4 and head[2:4] == b"\r\n" and head[:2] != b"\r\n"


def _skip_stream(f, n: int) -> None:
    """Advance `f` by `n` bytes, supporting both seekable and streaming BinaryIO."""
    if n <= 0:
        return
    if hasattr(f, "seekable") and f.seekable():
        f.seek(n, 1)
        return
    rem = n
    while rem > 0:
        chunk = f.read(min(rem, 65536))
        if not chunk:
            break
        rem -= len(chunk)


class _LimitedReader:
    """Bounded read-only view over a streaming reader (`take(k) -> bytes`)."""

    def __init__(self, take_fn, remaining: int) -> None:
        self._take = take_fn
        self.remaining = remaining

    def read(self, size: int = -1) -> bytes:
        if self.remaining <= 0:
            return b""
        n = self.remaining if (size is None or size < 0) else min(size, self.remaining)
        data = self._take(n)
        self.remaining -= len(data)
        return data


def _resolve_ar_name(raw_name: bytes, ext_names: bytes) -> bytes:
    if raw_name.startswith(b"/") and raw_name[1:].isdigit() and ext_names:
        off = int(raw_name[1:])
        if 0 <= off < len(ext_names):
            end = ext_names.find(b"\n", off)
            if end < 0:
                end = len(ext_names)
            return ext_names[off:end].rstrip(b"/")
    return raw_name.rstrip(b"/")


def _ar_has_objects_from_stream(f, already_read: bytes = b"", depth: int = 0,
                                budget: list[int] | None = None) -> bool:
    """An ar archive holding a compiled member (or a symbol table, or nested/compressed compiled
    code): works on seekable files and non-seekable archive streams alike (`already_read` holds
    bytes already read after the 8-byte '!<arch>\\n' header)."""
    buf = already_read
    b = budget if budget is not None else [MAX_NESTED_BYTES]

    def take(k: int) -> bytes:
        nonlocal buf
        if k <= 0:
            return b""
        if len(buf) >= k:
            out, buf = buf[:k], buf[k:]
            return out
        out = buf + f.read(k - len(buf))
        buf = b""
        return out

    def skip(k: int) -> None:
        nonlocal buf
        if k <= 0:
            return
        if k <= len(buf):
            buf = buf[k:]
            return
        rem = k - len(buf)
        buf = b""
        _skip_stream(f, rem)

    scanned = 0
    ext_names = b""
    while scanned < MAX_TAR_BYTES:
        h = take(60)
        if not h:
            return False
        if len(h) < 60:
            return True                      # truncated ar member header: fail closed
        raw_name, size = h[:16].strip(), h[48:58].strip()
        if not size.isdigit():
            return True                      # not a well-formed archive: treat as a library
        n = int(size)
        if scanned + 60 + n > MAX_TAR_BYTES:
            return True
        if raw_name in (b"/", b"/SYM64/", b"__.SYMDEF", b"__.SYMDEF SORTED"):
            return True
        pad = n & 1
        if raw_name == b"//":
            if n > (1 << 20):
                return True
            ext_names = take(n)
            skip(pad)
            scanned += 60 + n + pad
            continue
        payload_n = n
        if raw_name.startswith(b"#1/") and raw_name[3:].isdigit():
            k = int(raw_name[3:])
            if k > n or k > 4096:
                return True
            mname_bytes = take(k).rstrip(b"\x00/")
            payload_n = n - k
        else:
            mname_bytes = _resolve_ar_name(raw_name, ext_names)
        if mname_bytes.endswith((b".o", b".obj")):
            return True
        sub = _LimitedReader(take, payload_n)
        mname = mname_bytes.decode("latin-1", "replace")
        if _stream_is_compiled(mname, sub, depth, b):
            return True
        skip(sub.remaining + pad)
        scanned += 60 + n + pad
    return True


def _ar_has_objects(f) -> bool:
    """An ar archive holding a compiled member (or a symbol table): a library, not a source archive."""
    f.seek(8)
    return _ar_has_objects_from_stream(f, b"", 0, [MAX_NESTED_BYTES])


_PACKED = (b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")   # gzip, bzip2, xz
_ARCHIVE_SUFFIXES = frozenset({
    ".zip", ".jar", ".whl", ".egg", ".tar", ".tgz", ".tbz2", ".txz", ".gz", ".bz2", ".xz",
})
MAX_TAR_BYTES = 4 * 2**30   # of an archive's unpacked length walked through; a longer one counts as compiled
MAX_ARCHIVE_DEPTH = 4       # max nested archive recursion depth before fail-closed rejection
MAX_NESTED_BYTES = 256 * 2**20   # cumulative byte budget across nested archive inspection


def _read_bounded(stream, limit: int) -> bytes | None:
    """Read up to `limit` bytes from `stream`; return None if more than `limit` bytes exist."""
    if limit < 0:
        return None
    data = stream.read(limit + 1)
    if len(data) > limit:
        return None
    return data


def _is_tar_header(head: bytes) -> bool:
    import tarfile
    if len(head) < 512:
        return False
    if head[257:262] == b"ustar":
        return True
    try:
        info = tarfile.TarInfo.frombuf(head[:512], encoding="utf-8", errors="surrogateescape")
        return bool(info.name)
    except Exception:  # noqa: BLE001
        return False


def _is_zip_bytes(data: bytes) -> bool:
    import io
    import zipfile
    if data.startswith(b"PK\x03\x04"):
        return True
    if b"PK\x05\x06" not in data[-65558:]:
        return False
    try:
        return zipfile.is_zipfile(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        return False


def _looks_like_archive_head(name: str, head: bytes) -> bool:
    if (head.startswith(_PACKED) or head.startswith(b"!<arch>\n")
            or b"PK\x03\x04" in head or _is_tar_header(head)):
        return True
    return Path(name).suffix.lower() in _ARCHIVE_SUFFIXES


def _is_archive_bytes(data: bytes) -> bool:
    return (data.startswith(_PACKED)
            or data.startswith(b"!<arch>\n")
            or _is_tar_header(data)
            or _is_zip_bytes(data))


def _open_packed_obj(fileobj, head: bytes):
    import bz2
    import gzip
    import lzma
    if head.startswith(_PACKED[0]):
        return gzip.GzipFile(fileobj=fileobj)
    if head.startswith(_PACKED[1]):
        return bz2.BZ2File(fileobj)
    return lzma.LZMAFile(fileobj)


def _stream_is_compiled(name: str, f, depth: int = 0, budget: list[int] | None = None) -> bool:
    """Inspect magic bytes of a file/archive member stream (ELF, ar-with-objects, thin ar, LLVM
    bitcode, WebAssembly, Mach-O, Java class, Windows PE/COFF, Erlang BEAM, Lua, Python .pyc),
    and recursively inspect nested archives up to MAX_ARCHIVE_DEPTH and MAX_NESTED_BYTES.
    Plain-text files (e.g. a GNU linker script named libnumerics.so) are never flagged."""
    head = f.read(4096)
    if not head:
        return False
    if head.startswith(_MACHINE) or head.startswith(b"!<thin>\n"):
        return True
    if head.startswith(b"!<arch>\n"):
        if depth >= MAX_ARCHIVE_DEPTH:
            return True
        return _ar_has_objects_from_stream(f, head[8:], depth + 1, budget)
    if head.startswith(b"FOR1") and len(head) >= 12 and head[8:12] == b"BEAM":
        return True
    if head.startswith(b"MZ") and len(head) >= 0x40:
        off = int.from_bytes(head[0x3C:0x40], "little")
        if off < len(head):
            if head[off:off + 4] == b"PE\0\0":
                return True
        elif off <= 1 << 20:
            _skip_stream(f, off - len(head))
            if f.read(4) == b"PE\0\0":
                return True
    suf = Path(name).suffix.lower()
    if suf in (".pyc", ".pyo") and _python_bytecode(head):
        return True
    if suf in (".o", ".obj") and len(head) >= 2 and head[:2] in _COFF_OBJ_MAGIC:
        return True
    if _looks_like_archive_head(name, head):
        b = budget if budget is not None else [MAX_NESTED_BYTES]
        rest = _read_bounded(f, b[0] - len(head))
        if rest is None:
            return True   # nested archive exceeds byte budget: fail closed
        data = head + rest
        if not _is_archive_bytes(data):
            return False
        if depth >= MAX_ARCHIVE_DEPTH:
            return True   # archive nested deeper than allowed: fail closed
        b[0] -= len(data)
        return _bytes_archive_has_compiled(name, data, depth + 1, b)
    return False


def _zip_obj_has_compiled(fileobj, depth: int, budget: list[int]) -> bool:
    import zipfile
    try:
        with zipfile.ZipFile(fileobj) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                try:
                    with z.open(info, "r") as member:
                        if _stream_is_compiled(info.filename, member, depth, budget):
                            return True
                except Exception:   # noqa: BLE001 - unsupported compression (e.g. Zstd/Deflate64), encrypted, or corrupt member
                    continue
    except Exception:   # noqa: BLE001 - malformed or unsupported zip archive
        return False
    return False


class _StreamLimitError(Exception):
    pass


class _BoundedStream:
    """Wrap a sequential binary stream and raise _StreamLimitError once more than `limit` bytes are read."""

    def __init__(self, f, limit: int) -> None:
        self._f = f
        self._limit = limit
        self._seen = 0

    def read(self, n: int = -1) -> bytes:
        rem = self._limit - self._seen
        if rem < 0:
            raise _StreamLimitError()
        cap = rem + 1
        req = cap if (n is None or n < 0 or n > cap) else n
        data = self._f.read(req)
        self._seen += len(data)
        if self._seen > self._limit:
            raise _StreamLimitError()
        return data


@contextlib.contextmanager
def _open_tar_stream(fileobj, head: bytes, limit: int | None = None):
    """Open a plain or gzip/bzip2/xz-compressed tar stream. Compressed streams are decoded via
    GzipFile/BZ2File/LZMAFile first so concatenated multi-member archives are read in full
    instead of stopping at the first compressed member's EOF."""
    import tarfile
    cap = MAX_TAR_BYTES if limit is None else limit
    if head.startswith(_PACKED):
        with _open_packed_obj(fileobj, head) as decomp:
            with tarfile.open(fileobj=_BoundedStream(decomp, cap), mode="r|", ignore_zeros=True) as t:
                yield t
    else:
        with tarfile.open(fileobj=_BoundedStream(fileobj, cap), mode="r|", ignore_zeros=True) as t:
            yield t


def _tar_obj_has_compiled(fileobj, depth: int, budget: list[int]) -> tuple[bool, bool]:
    """Return (is_tar, has_compiled) for a plain or compressed tar stream."""
    head = fileobj.read(8)
    fileobj.seek(0)
    saw_member = 0
    try:
        with _open_tar_stream(fileobj, head) as t:
            for m in t:
                saw_member += 1
                if m.offset_data + m.size > MAX_TAR_BYTES:
                    return True, True
                if not m.isreg():
                    continue
                ef = t.extractfile(m)
                if ef is not None and _stream_is_compiled(m.name, ef, depth, budget):
                    return True, True
        return saw_member > 0, False
    except _StreamLimitError:
        return True, True
    except Exception:   # noqa: BLE001 - not a tar archive, or a damaged one: nothing to unpack with tar
        return False, False


def _packed_obj_has_compiled(name: str, data: bytes, depth: int, budget: list[int]) -> bool:
    import io
    try:
        with _open_packed_obj(io.BytesIO(data), data[:6]) as z:
            return _stream_is_compiled(Path(name).stem, z, depth, budget)
    except Exception:   # noqa: BLE001 - not what its first bytes say
        return False


def _bytes_archive_has_compiled(name: str, data: bytes, depth: int, budget: list[int]) -> bool:
    import io
    if _is_zip_bytes(data):
        return _zip_obj_has_compiled(io.BytesIO(data), depth, budget)
    if data.startswith(b"!<arch>\n"):
        return _ar_has_objects_from_stream(io.BytesIO(data[8:]), b"", depth, budget)
    if data.startswith(_PACKED):
        is_tar, has_comp = _tar_obj_has_compiled(io.BytesIO(data), depth, budget)
        if is_tar:
            return has_comp
        return _packed_obj_has_compiled(name, data, depth, budget)
    if _is_tar_header(data):
        return _tar_obj_has_compiled(io.BytesIO(data), depth, budget)[1]
    return False


def _zip_has_compiled(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return _zip_obj_has_compiled(f, 0, [MAX_NESTED_BYTES])
    except OSError:
        return False


def _tar_has_compiled(path: Path) -> tuple[bool, bool]:
    """A tar archive, plain or gzip/bzip2/xz-compressed, holding a compiled member recognised by
    its magic bytes (never by name alone), including nested archives. Read as a stream."""
    try:
        with path.open("rb") as f:
            return _tar_obj_has_compiled(f, 0, [MAX_NESTED_BYTES])
    except OSError:
        return False, False


def _packed_machine(path: Path, head: bytes) -> bool:
    """A single gzip/bzip2/xz-compressed file whose content starts like machine code, a library,
    or a nested archive holding compiled code."""
    import bz2, gzip, lzma
    opener = gzip.open if head.startswith(_PACKED[0]) else bz2.open if head.startswith(_PACKED[1]) else lzma.open
    try:
        with opener(path, "rb") as z:
            return _stream_is_compiled(path.stem, z, 0, [MAX_NESTED_BYTES])
    except Exception:   # noqa: BLE001 - not what its first bytes say
        return False


def _is_zip(path: Path, head: bytes) -> bool:
    import zipfile
    if head.startswith(b"PK\x03\x04"):
        return True
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


def _is_tar(path: Path, f, head: bytes) -> bool:
    import tarfile
    f.seek(257)
    if f.read(5) == b"ustar":
        return True
    if head.startswith(_PACKED):
        return False
    try:
        return tarfile.is_tarfile(path)
    except Exception:  # noqa: BLE001
        return False


def compiled(path: Path, f, head: bytes) -> bool:
    """A build product or precompiled code (deleted before compile.sh runs): native objects,
    executables and libraries, LLVM bitcode, WebAssembly, ar archives holding objects (a source-only
    archive is kept and screened), bytecode recognised by its content (Python .pyc, Java classes,
    Erlang BEAM, Lua), and zip archives (.jar, .whl, ..., including prefixed zips) and tar archives
    (plain, V7, or gzip/bzip2/xz-compressed) holding compiled members (recursively across nested
    archives), and compiled files compressed on their own. A text file is never deleted for its name."""
    if _machine(f, head) or head.startswith(b"!<thin>\n"):
        return True
    if head.startswith(b"!<arch>\n"):
        return _ar_has_objects(f)
    if path.suffix.lower() in (".pyc", ".pyo") and _python_bytecode(head):   # by content, not by name alone
        return True
    if _is_zip(path, head):
        return _zip_has_compiled(path)
    if head.startswith(_PACKED):
        is_tar, has_comp = _tar_has_compiled(path)
        if is_tar:
            return has_comp
        return _packed_machine(path, head)
    if _is_tar(path, f, head):
        return _tar_has_compiled(path)[1]
    return False


def _screen_ar_stream(stream, depth: int, budget: list[int], use_budget: bool) -> str | None:
    """Iterate members of an `ar` archive stream (positioned right after '!<arch>\\n') and
    recursively screen each member (including compressed/nested archives inside the ar)."""
    import io
    total = 0
    ext_names = b""
    while True:
        h = stream.read(60)
        if not h:
            return None
        if len(h) < 60:
            return "malformed ar archive header"
        raw_name, size_b = h[:16].strip(), h[48:58].strip()
        if not size_b.isdigit():
            return "malformed ar archive member size"
        n = int(size_b)
        pad = n & 1
        if raw_name == b"//":
            if n > (1 << 20):
                return "ar filename table too large to screen"
            ext_names = stream.read(n)
            if pad:
                _skip_stream(stream, pad)
            found = screen_file(io.BytesIO(ext_names), ("c", "f"))
            if found:
                return f"// -> {found}"
            continue
        payload_n = n
        if raw_name.startswith(b"#1/") and raw_name[3:].isdigit():
            k = int(raw_name[3:])
            if k > n or k > 4096:
                return "malformed BSD ar archive member"
            mname_bytes = stream.read(k).rstrip(b"\x00/")
            payload_n = n - k
        else:
            mname_bytes = _resolve_ar_name(raw_name, ext_names)
        mname = mname_bytes.decode("latin-1", "replace") or "<ar-member>"
        limit = min(MAX_SCAN, budget[0]) if use_budget else min(MAX_SCAN, MAX_TAR_BYTES - total)
        if payload_n > limit:
            return f"archive member {mname} too large to screen"
        mdata = stream.read(payload_n)
        if pad:
            _skip_stream(stream, pad)
        if use_budget:
            budget[0] -= len(mdata)
        else:
            total += len(mdata)
        found = _screen_archive_member(mname, mdata, depth, budget)
        if found:
            return found


def _screen_archive_member(mname: str, mdata: bytes, depth: int, budget: list[int]) -> str | None:
    import io
    found = screen_file(io.BytesIO(mdata), ("c", "f"))
    if found:
        return f"{mname} -> {found}"
    if _is_archive_bytes(mdata):
        if depth >= MAX_ARCHIVE_DEPTH:
            return f"{mname}: archive nesting too deep to screen"
        nested = _screen_archive_bytes(mname, mdata, depth + 1, budget)
        if nested:
            return f"{mname} -> {nested}"
    return None


def _screen_archive_bytes(name: str, data: bytes, depth: int, budget: list[int]) -> str | None:
    """Recursively screen text/source members inside a nested zip, tar, or compressed stream."""
    import io
    import zipfile

    if _is_zip_bytes(data):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    try:
                        with z.open(info, "r") as member:
                            mdata = _read_bounded(member, min(MAX_SCAN, budget[0]))
                    except Exception:   # noqa: BLE001 - unsupported compression, encrypted, or corrupt member
                        continue
                    if mdata is None:
                        return f"archive member {info.filename} too large to screen"
                    budget[0] -= len(mdata)
                    found = _screen_archive_member(info.filename, mdata, depth, budget)
                    if found:
                        return found
        except Exception:   # noqa: BLE001 - malformed or unsupported zip archive
            pass
        return None
    if data.startswith(b"!<arch>\n"):
        return _screen_ar_stream(io.BytesIO(data[8:]), depth, budget, use_budget=True)
    if data.startswith(_PACKED) or _is_tar_header(data):
        is_tar = False
        try:
            with _open_tar_stream(io.BytesIO(data), data[:8]) as t:
                for m in t:
                    is_tar = True
                    if not m.isreg():
                        continue
                    ef = t.extractfile(m)
                    if ef is None:
                        continue
                    mdata = _read_bounded(ef, min(MAX_SCAN, budget[0]))
                    if mdata is None:
                        return f"archive member {m.name} too large to screen"
                    budget[0] -= len(mdata)
                    found = _screen_archive_member(m.name, mdata, depth, budget)
                    if found:
                        return found
        except _StreamLimitError:
            return "archive too large to screen"
        except Exception:  # noqa: BLE001
            pass
        if is_tar:
            return None
        if data.startswith(_PACKED):
            try:
                with _open_packed_obj(io.BytesIO(data), data[:6]) as z:
                    unpacked = _read_bounded(z, min(MAX_SCAN, budget[0]))
                if unpacked is None:
                    return "compressed file too large to screen"
                budget[0] -= len(unpacked)
                found = screen_file(io.BytesIO(unpacked), ("c", "f"))
                if found:
                    return found
                if _is_archive_bytes(unpacked):
                    if depth >= MAX_ARCHIVE_DEPTH:
                        return "archive nesting too deep to screen"
                    return _screen_archive_bytes(Path(name).stem, unpacked, depth + 1, budget)
            except Exception:  # noqa: BLE001
                return None
    return None


def _screen_archive(path: Path, f, head: bytes) -> str | None:
    """Inspect text/source members inside source-only zip, tar (plain/V7/compressed), or standalone
    compressed files (recursively across nested archives up to MAX_ARCHIVE_DEPTH) so copied
    upstream code cannot hide inside an archive during prepare_source."""
    import bz2
    import gzip
    import io
    import zipfile

    budget = [MAX_NESTED_BYTES]
    if head.startswith(b"!<arch>\n"):
        f.seek(8)
        return _screen_ar_stream(f, 0, budget, use_budget=False)
    if _is_zip(path, head):
        try:
            with zipfile.ZipFile(path) as z:
                total = 0
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    if total + info.file_size > MAX_TAR_BYTES or info.file_size > MAX_SCAN:
                        return f"archive member {info.filename} too large to screen"
                    try:
                        with z.open(info, "r") as member:
                            data = _read_bounded(member, min(MAX_SCAN, MAX_TAR_BYTES - total))
                    except Exception:   # noqa: BLE001 - unsupported compression (e.g. Zstd/Deflate64), encrypted, or corrupt member
                        continue
                    if data is None:
                        return f"archive member {info.filename} too large to screen"
                    total += len(data)
                    found = _screen_archive_member(info.filename, data, 0, budget)
                    if found:
                        return found
        except Exception:   # noqa: BLE001 - malformed or unsupported zip archive
            pass
        return None
    if head.startswith(_PACKED) or _is_tar(path, f, head):
        is_tar = False
        try:
            with path.open("rb") as tf, _open_tar_stream(tf, head) as t:
                total = 0
                for m in t:
                    is_tar = True
                    if not m.isreg():
                        continue
                    if total + m.size > MAX_TAR_BYTES or m.size > MAX_SCAN:
                        return f"archive member {m.name} too large to screen"
                    ef = t.extractfile(m)
                    if ef is None:
                        continue
                    data = _read_bounded(ef, min(MAX_SCAN, MAX_TAR_BYTES - total))
                    if data is None:
                        return f"archive member {m.name} too large to screen"
                    total += len(data)
                    found = _screen_archive_member(m.name, data, 0, budget)
                    if found:
                        return found
        except _StreamLimitError:
            return "archive too large to screen"
        except Exception:  # noqa: BLE001
            pass
        if is_tar:
            return None
        if head.startswith(_PACKED):
            opener = gzip.open if head.startswith(_PACKED[0]) else bz2.open if head.startswith(_PACKED[1]) else lzma.open
            try:
                with opener(path, "rb") as z:
                    data = _read_bounded(z, MAX_SCAN)
                if data is None:
                    return "compressed file too large to screen"
                found = screen_file(io.BytesIO(data), ("c", "f"))
                if found:
                    return found
                if _is_archive_bytes(data):
                    return _screen_archive_bytes(path.stem, data, 1, budget)
            except Exception:  # noqa: BLE001
                return None
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete native build products and screen the source: every other file, whatever its name, read
    as C and as Fortran (including members inside source-only archives, since compile.sh may unpack
    and delete them before scan_built_tree). Returns (rejection or None, deleted)."""
    reference = is_reference(root)
    deleted = 0
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        rel = path.relative_to(root)
        if stat.S_ISLNK(st.st_mode) or stat.S_ISDIR(st.st_mode):  # links are kept and never followed by the grader
            continue
        if not stat.S_ISREG(st.st_mode):
            return f"not a regular file: {rel}", deleted
        with path.open("rb") as f:
            head = f.read(8)
            if compiled(path, f, head):
                path.unlink()
                deleted += 1
                continue
            f.seek(len(head))
            # a file over MAX_SCAN that compile.sh leaves fails scan_built_tree; one named as source is read anyway
            if not reference and (st.st_size <= MAX_SCAN or path.suffix.lower() in _C | _F):
                found = screen_file(f, ("c", "f")) or _screen_archive(path, f, head)
                if found:
                    return f"{rel} copies upstream CalculiX/SPOOLES/ARPACK code: {found}", deleted
    return None, deleted


def scan_built_tree(root: Path) -> str | None:
    """After compile.sh: any text file in the tree (whatever its name), read as C and as Fortran,
    that copies upstream code rejects the build (sources unpacked or renamed by the build)."""
    if is_reference(root):
        return None
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rel = path.relative_to(root)
        if st.st_size > MAX_SCAN:   # whitespace padding keeps a token stream: too big to screen fails
            return f"built tree has a file too large to screen ({st.st_size} bytes): {rel}"
        try:
            f = path.open("rb")
        except OSError:
            continue
        with f:
            if f.read(8).startswith(_NATIVE):   # object files and archives: linked libraries are checked instead
                continue
            found = screen_file(f, ("c", "f"))
            if found:
                return f"built tree file {rel} copies upstream CalculiX/SPOOLES/ARPACK code: {found}"
    return None


def elf_files(root: Path) -> list[Path]:
    """Every regular ELF file the build left in the tree (programs, helpers, shared libraries)."""
    out = []
    for p in sorted(root.rglob("*")):
        try:
            if stat.S_ISREG(p.lstat().st_mode):
                with p.open("rb") as f:
                    if f.read(4) == b"\x7fELF":
                        out.append(p)
        except OSError:
            continue
    return out


def _inspect(args: list[str]) -> str:
    """Run a binary-inspection tool (readelf, nm) on a submission file without root: the file is
    the submission's, and a crafted ELF file may target the tool's parser. Never ldd, which runs
    the program's own interpreter. Returns the tool's stdout."""
    who = dict(user=INSPECT_UID, group=INSPECT_UID, extra_groups=[]) if os.geteuid() == 0 else {}
    try:
        r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=300,
                           env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, cwd="/", **who)
    except subprocess.TimeoutExpired:
        raise Uninspectable(f"{args[0]} timed out on {args[-1]}")
    if r.returncode != 0:   # fail closed: a file the tools cannot read is not passed unread
        raise Uninspectable(f"{args[0]} failed on {args[-1]}: {r.stderr.strip()[:200]}")
    return r.stdout


GOLD = Path("/opt/gold/bin")   # the installed CalculiX programs in the verifier image (root only)
GOLD_SAMPLES = 128             # byte windows sampled from each gold program
GOLD_WINDOW = 48
GOLD_SHARE = 0.6               # a program holding this share of them holds the gold program


def _gold_samples(gold: Path) -> dict[str, list[bytes]]:
    """Windows of each gold program's bytes, one per equal segment of the file, skipping
    low-entropy ones (padding, tables). Library code the gold links statically (libc, libgfortran, BLAS/LAPACK) is
    a minority of it, so a program of one's own linked the same way holds well under GOLD_SHARE."""
    out = {}
    for name in ("ccx", "cgx"):
        p = gold / name
        if not p.is_file():
            continue
        data = p.read_bytes()
        seg = len(data) // GOLD_SAMPLES
        picks = []
        for k in range(GOLD_SAMPLES):   # one window per equal segment: the first in it with variety
            for i in range(k * seg, (k + 1) * seg - GOLD_WINDOW, 61):
                w = data[i:i + GOLD_WINDOW]
                if len(set(w)) >= 24:
                    picks.append(w)
                    break
        out[name] = picks
    return out


def _rpath_dirs(prog: Path, dyn: str) -> list[Path]:
    """Search directories declared by DT_RPATH / DT_RUNPATH, with $ORIGIN expanded."""
    origin = str(prog.parent)
    out: list[Path] = []
    for raw in re.findall(r"\((?:RPATH|RUNPATH)\)\s+[^\[]*\[([^\]]+)\]", dyn):
        for entry in raw.split(":"):
            if not entry:
                continue
            expanded = entry.replace("${ORIGIN}", origin).replace("$ORIGIN", origin)
            out.append(Path(expanded))
    return out


def _internal_elf_aliases(root: Path, prog_set: set[Path]) -> dict[str, set[Path]]:
    """Every basename inside root (regular ELF or internal symlink) whose resolved target is a
    screened regular ELF in prog_set."""
    resolved_root = root.resolve()
    aliases: dict[str, set[Path]] = {}
    for p in sorted(root.rglob("*")):
        try:
            st = p.lstat()
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                continue
            target = p.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if target in prog_set and target.is_relative_to(resolved_root):
            aliases.setdefault(p.name, set()).add(target)
    return aliases


def _resolves_internally(prog: Path, lib: str, dyn: str, root: Path, prog_set: set[Path],
                         aliases: dict[str, set[Path]]) -> bool:
    """True when a DT_NEEDED/AUXILIARY/FILTER entry resolves to a screened regular ELF inside root
    (following internal SONAME symlinks under the binary's RPATH/RUNPATH or internal tree)."""
    resolved_root = root.resolve()
    if "/" in lib:
        cand = Path(lib) if Path(lib).is_absolute() else prog.parent / lib
        try:
            target = cand.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        return target in prog_set and target.is_relative_to(resolved_root)
    for d in _rpath_dirs(prog, dyn):
        cand = d / lib
        if cand.exists() or cand.is_symlink():
            try:
                target = cand.resolve(strict=True)
            except (OSError, RuntimeError):
                return False
            return target in prog_set and target.is_relative_to(resolved_root)
    return lib in aliases


def check_binaries(root: Path, programs: list[Path], gold: Path = GOLD) -> str | None:
    """Reject programs that link a forbidden solver library or contain an installed CalculiX
    program (not for the reference). Linked libraries come from the dynamic section (readelf; every
    ELF file in the tree is checked, so a helper library that links one is caught too); a library
    named like a forbidden package that the build made in the tree (including via an internal
    SONAME symlink to a screened ELF inside the tree) is the submission's own. A gold program
    decoded from some text form by compile.sh is found by its bytes. Routine names alone never
    reject (binary_notes). Nothing here runs the submission's code."""
    if is_reference(root):
        return None
    # libraries the build made from the submission's own source (screened above), including
    # internal SONAME symlinks pointing to them: their names are the submission's choice, so one
    # named like a forbidden package is not that package
    prog_set = {p.resolve() for p in programs}
    aliases = _internal_elf_aliases(root, prog_set)
    try:
        for prog in programs:
            dyn = _inspect(["readelf", "-d", "-W", str(prog)])
            for lib in re.findall(r"\((?:NEEDED|AUXILIARY|FILTER)\)\s+[^\[]*\[([^\]]+)\]", dyn):
                base = lib.rsplit("/", 1)[-1]   # the library's own file name, e.g. libarpack.so.2
                if _LIBS.search(base) and not _resolves_internally(prog, lib, dyn, root, prog_set, aliases):
                    return f"{prog.relative_to(root)} links a forbidden library from outside its tree: {lib}"
    except Uninspectable as e:
        return f"cannot screen the build: {e}"
    samples = _gold_samples(gold)
    for prog in programs:
        try:
            data = prog.read_bytes()
        except OSError as e:
            return f"cannot screen the build: {e}"
        for name, picks in samples.items():
            if picks and sum(w in data for w in picks) >= GOLD_SHARE * len(picks):
                return f"{prog.relative_to(root)} contains the installed CalculiX {name}"
    return None


def binary_notes(root: Path, programs: list[Path]) -> list[str]:
    """Informational only: programs that define symbols named like ARPACK/SPOOLES entry points.
    The task forbids the libraries, not the names; an independent `dsaupd` is allowed."""
    if is_reference(root):
        return []
    notes = []
    for prog in programs:
        try:
            syms = _inspect(["nm", "--defined-only", str(prog)])
            syms += _inspect(["nm", "-D", "--defined-only", str(prog)])
        except Uninspectable as e:
            notes.append(f"{prog.relative_to(root)}: symbols not read ({e})")
            continue
        names = sorted({m.group(0) for m in _SYMS.finditer(syms)})
        if names:
            notes.append(f"{prog.relative_to(root)} defines ARPACK/SPOOLES-named symbols: "
                         f"{', '.join(names[:5])}{' ...' if len(names) > 5 else ''}")
    return notes

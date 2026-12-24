"""Prepare a fresh build and identify entire upstream implementation files."""

from __future__ import annotations

import bz2
import copy
import gzip
import hashlib
import hmac
import importlib.util
import io
import lzma
import re
import shutil
import stat
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_CPP = {  # suffixes of the upstream files in upstream.sha256
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".ipp",
    ".inl",
    ".l",
    ".y",
}
# The reference solution is OpenFOAM's own source. It carries a key made for each bundle; only
# the key's digest is here, so a submission cannot claim it.
_REFERENCE = Path(__file__).with_name("reference.sha256")
_MAX_SOURCE_BYTES = 16 << 20  # far above any OpenFOAM source file
_MAX_UNPACKED = 4 << 30  # bound unpacked archive bytes against zip-bombs
_MAX_DEPTH = 3
_COMPILED = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_BYTECODE_SUFFIXES = frozenset({".pyc", ".pyo"})
_LZMA_SUFFIXES = frozenset({".lzma", ".tlz"})
_PYC_MAGIC = importlib.util.MAGIC_NUMBER
_GZIP_MAGIC = b"\x1f\x8b\x08"
_XZ_MAGIC = b"\xfd7zXZ\x00"
_BZIP2 = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_ZSTD = b"\x28\xb5\x2f\xfd"
_OPAQUE = (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ZIP = b"PK\x03\x04"
_ZERO_BLOCK = b"\x00" * 512
_ZERO_CHUNK = b"\x00" * 65536
_CHUNK_INIT = 512
_CHUNK_SIZE = 65536
_MAX_COMMENT_BYTES = 65536
_MAX_EMPTY_ZIP_DIR_BYTES = 64
_ZIP_ZSTANDARD = getattr(zipfile, "ZIP_ZSTANDARD", 93)
_SAFE_TAR_REG_TYPES = frozenset({tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE})
_SAFE_TAR_TYPES = _SAFE_TAR_REG_TYPES | frozenset(
    {tarfile.DIRTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE}
)
_SAFE_ZIP_EXTRA_IDS = frozenset(
    {
        0x0001,  # ZIP64 extended information
        0x000A,  # NTFS timestamps
        0x000D,  # UNIX
        0x5455,  # Extended timestamp
        0x5855,  # Info-ZIP Unix
        0x6375,  # Info-ZIP Unicode comment
        0x7075,  # Info-ZIP Unicode path
        0x7855,  # Info-ZIP Unix (type 2)
        0x7875,  # Info-ZIP New Unix
    }
)
_SAFE_PAX_KEYS = frozenset(
    {
        "atime",
        "charset",
        "ctime",
        "gid",
        "gname",
        "hdrcharset",
        "linkpath",
        "mtime",
        "path",
        "size",
        "uid",
        "uname",
    }
)

try:
    from compression import zstd as _stdlib_zstd
except ImportError:
    _stdlib_zstd = None

try:
    import zstandard as _thirdparty_zstd
except ImportError:
    _thirdparty_zstd = None
_SCAN_STEP = re.compile(rb'//[^\n]*|/\*|["\']|\w+|[^\s]')
_DQUOTE = re.compile(rb'"(?:\\.|[^"\\])*"', re.DOTALL)
_SQUOTE = re.compile(rb"'(?:\\.|[^'\\])*'", re.DOTALL)


def fingerprint(source: bytes) -> str | None:
    """Fingerprint a substantive C++ implementation independently of its comments and spacing.

    Uses a strictly linear-time single-pass scanner equivalent to the original token regex:
    once an unclosed `/*`, `"`, or `'` scan reaches EOF without a matching closer, no later
    opener of the same delimiter can close either, avoiding O(N^2) backtracking.

    Args:
        source: Complete file contents from the upstream indexer or a submission.

    Returns:
        A SHA-256 digest of the token stream, or None for short or non-text files.
    """
    if b"\0" in source:
        return None
    tokens: list[bytes] = []
    pos = 0
    n = len(source)
    no_block = False
    no_dquote = False
    no_squote = False
    search = _SCAN_STEP.search
    while pos < n:
        m = search(source, pos)
        if m is None:
            break
        tok = m.group()
        pos = m.end()
        if tok.startswith(b"//"):
            continue
        if tok == b"/*":
            if not no_block:
                end = source.find(b"*/", pos)
                if end != -1:
                    pos = end + 2
                    continue
                no_block = True
            tokens.append(b"/")
            pos = m.start() + 1
            continue
        if tok == b'"':
            if not no_dquote:
                qm = _DQUOTE.match(source, m.start())
                if qm is not None:
                    tokens.append(qm.group())
                    pos = qm.end()
                    continue
                no_dquote = True
            tokens.append(b'"')
            continue
        if tok == b"'":
            if not no_squote:
                qm = _SQUOTE.match(source, m.start())
                if qm is not None:
                    tokens.append(qm.group())
                    pos = qm.end()
                    continue
                no_squote = True
            tokens.append(b"'")
            continue
        tokens.append(tok)
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


class _MemorySliceIO(io.RawIOBase):
    """Zero-copy read-only seekable slice over a memoryview buffer."""

    def __init__(self, view: memoryview, start: int = 0) -> None:
        self._view = view[start:]
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self._pos + offset
        elif whence == io.SEEK_END:
            new_pos = len(self._view) + offset
        else:
            raise ValueError(f"invalid whence: {whence}")
        if new_pos < 0:
            raise ValueError(f"negative seek position: {new_pos}")
        self._pos = new_pos
        return self._pos

    def readinto(self, b) -> int:
        if self._pos >= len(self._view):
            return 0
        with memoryview(b).cast("B") as dst:
            avail = self._view[self._pos : self._pos + len(dst)]
            n = len(avail)
            dst[:n] = avail
        self._pos += n
        return n

    def read(self, size: int = -1) -> bytes:
        if self._pos >= len(self._view):
            return b""
        if size is None or size < 0:
            chunk = self._view[self._pos :].tobytes()
            self._pos = len(self._view)
            return chunk
        end = min(len(self._view), self._pos + size)
        chunk = self._view[self._pos : end].tobytes()
        self._pos = end
        return chunk


class _Found(Exception):
    def __init__(self, kind: str, name: str):
        self.kind, self.name = kind, name


class _Budget:
    def __init__(self, limit: int | None = None):
        self.left = _MAX_UNPACKED if limit is None else limit
        self.probe_left = self.left

    def take(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "")

    def take_probe(self, n: int) -> None:
        self.probe_left -= n


def _is_bytecode(name: str, head: bytes) -> bool:
    return PurePosixPath(name).suffix.lower() in _BYTECODE_SUFFIXES or head.startswith(
        _PYC_MAGIC
    )


def _stream_kind(data: bytes) -> str | None:
    if data.startswith(_GZIP_MAGIC):
        return "gzip"
    if data.startswith(_XZ_MAGIC):
        return "xz"
    if data.startswith(b"BZh") and _BZIP2.match(data[:10]):
        return "bz2"
    return None


def _looks_like_lzma_alone_header(head: bytes) -> bool:
    """Cheap pre-check for a 14-byte legacy .lzma (FORMAT_ALONE) header."""
    if len(head) < 14:
        return False
    props, dsize, usize = struct.unpack_from("<BIQ", head, 0)
    if props >= 225 or head[13] != 0:
        return False
    if usize != 0xFFFFFFFFFFFFFFFF and usize > (1 << 38):
        return False
    return dsize <= (1536 << 20)


def _probe_lzma_alone_bytes(
    data: bytes, limit: int, budget: _Budget | None = None
) -> bool:
    """True iff `data` decodes cleanly as a legacy FORMAT_ALONE stream or validly exceeds `limit`."""
    if not _looks_like_lzma_alone_header(data):
        return False
    cap = limit if budget is None else min(limit, budget.left, budget.probe_left)
    cap = max(0, cap)
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    mv = memoryview(data)
    n = len(data)
    pos = 0
    total = 0
    try:
        while pos < n and not dec.eof:
            chunk = mv[pos : pos + _CHUNK_SIZE]
            pos += len(chunk)
            remaining = (cap + 1) - total
            if remaining <= 0:
                if budget is not None:
                    budget.probe_left = -1
                return True
            out = dec.decompress(chunk, max_length=min(remaining, _CHUNK_SIZE))
            if out:
                total += len(out)
                if budget is not None:
                    budget.take_probe(len(out))
            if total > cap:
                if budget is not None:
                    budget.probe_left = -1
                return True
            while not dec.eof and not dec.needs_input:
                remaining = (cap + 1) - total
                if remaining <= 0:
                    if budget is not None:
                        budget.probe_left = -1
                    return True
                more = dec.decompress(b"", max_length=min(remaining, _CHUNK_SIZE))
                if not more:
                    break
                total += len(more)
                if budget is not None:
                    budget.take_probe(len(more))
                if total > cap:
                    if budget is not None:
                        budget.probe_left = -1
                    return True
    except lzma.LZMAError:
        return False
    return dec.eof and not dec.unused_data and pos == n


def _probe_lzma_alone_stream(
    stream: io.BufferedReader, limit: int, budget: _Budget | None = None
) -> bool:
    """True iff `stream` decodes cleanly as a legacy FORMAT_ALONE stream or validly exceeds `limit`."""
    stream.seek(0)
    cap = limit if budget is None else min(limit, budget.left, budget.probe_left)
    cap = max(0, cap)
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    total = 0
    try:
        while not dec.eof:
            chunk = stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            remaining = (cap + 1) - total
            if remaining <= 0:
                if budget is not None:
                    budget.probe_left = -1
                return True
            out = dec.decompress(chunk, max_length=min(remaining, _CHUNK_SIZE))
            if out:
                total += len(out)
                if budget is not None:
                    budget.take_probe(len(out))
            if total > cap:
                if budget is not None:
                    budget.probe_left = -1
                return True
            while not dec.eof and not dec.needs_input:
                remaining = (cap + 1) - total
                if remaining <= 0:
                    if budget is not None:
                        budget.probe_left = -1
                    return True
                more = dec.decompress(b"", max_length=min(remaining, _CHUNK_SIZE))
                if not more:
                    break
                total += len(more)
                if budget is not None:
                    budget.take_probe(len(more))
                if total > cap:
                    if budget is not None:
                        budget.probe_left = -1
                    return True
        if not dec.eof or dec.unused_data:
            return False
        return stream.read(1) == b""
    except lzma.LZMAError:
        return False


def _is_lzma_alone_bytes(
    data: bytes,
    name: str = "",
    limit: int | None = None,
    budget: _Budget | None = None,
) -> bool:
    """True for legacy .lzma streams.

    Files with an explicit .lzma/.tlz suffix are always treated as legacy LZMA so
    corrupt or trailing-garbage archives are rejected. Without that suffix, streams
    that decode cleanly to EOF (or validly exceed the remaining archive/probe budget)
    match so ordinary binary files are not misclassified while unnamed .lzma bombs
    still enter `_scan_archive` for budget enforcement.
    """
    if name and PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES:
        return True
    cap = (
        budget.left
        if budget is not None and limit is None
        else (_MAX_UNPACKED if limit is None else limit)
    )
    return _probe_lzma_alone_bytes(data, cap, budget=budget)


def _is_zstd_skippable(head: bytes) -> bool:
    return len(head) >= 4 and head[1:4] == b"\x2a\x4d\x18" and 0x50 <= head[0] <= 0x5F


def _is_zstd(head: bytes) -> bool:
    """True for standard Zstandard frames or Zstandard skippable frames."""
    return head.startswith(_ZSTD) or _is_zstd_skippable(head)


def _read_zstd(data: bytes, limit: int) -> bytes:
    """Decompress Zstandard frames up to `limit` bytes in O(N) time; reject non-zero
    skippable frames, trailing garbage, truncation, or missing decoder."""
    if _stdlib_zstd is None and _thirdparty_zstd is None:
        raise _Found("opaque", "")
    mv = memoryview(data)
    n = len(data)
    pos = 0
    parts: list[bytes] = []
    total = 0
    dctx = None if _stdlib_zstd is not None else _thirdparty_zstd.ZstdDecompressor()
    while pos < n:
        if n - pos < 4:
            raise EOFError("truncated zstd stream")
        head4 = data[pos : pos + 4]
        if _is_zstd_skippable(head4):
            if n - pos < 8:
                raise EOFError("truncated zstd skippable frame")
            skip_size = struct.unpack_from("<I", data, pos + 4)[0]
            if pos + 8 + skip_size > n:
                raise EOFError("truncated zstd skippable frame")
            if skip_size > 0:
                raise _Found("opaque", "")
            pos += 8
            continue
        if head4 != _ZSTD:
            raise ValueError("trailing non-zstd data")
        if total >= limit:
            raise _Found("opaque", "")
        if _stdlib_zstd is not None:
            d = _stdlib_zstd.ZstdDecompressor()
            step = _CHUNK_INIT
            while not d.eof:
                if pos >= n:
                    raise EOFError("truncated zstd stream")
                chunk_in = mv[pos : pos + step]
                pos += len(chunk_in)
                if step < _CHUNK_SIZE:
                    step = min(_CHUNK_SIZE, step * 2)
                remaining = limit - total
                if remaining <= 0:
                    raise _Found("opaque", "")
                out = d.decompress(chunk_in, max_length=remaining)
                if out:
                    total += len(out)
                    parts.append(out)
                while not d.eof and not d.needs_input:
                    remaining = limit - total
                    if remaining <= 0:
                        raise _Found("opaque", "")
                    more = d.decompress(b"", max_length=remaining)
                    if not more:
                        break
                    total += len(more)
                    parts.append(more)
                if total >= limit:
                    raise _Found("opaque", "")
            pos -= len(d.unused_data)
        else:
            params = _thirdparty_zstd.get_frame_parameters(mv[pos : min(n, pos + 18)])
            known_size = params.content_size != _thirdparty_zstd.CONTENTSIZE_UNKNOWN
            if known_size and params.content_size >= limit - total:
                raise _Found("opaque", "")
            d = dctx.decompressobj()
            step = _CHUNK_INIT if known_size else 64
            while not d.eof:
                if pos >= n:
                    raise EOFError("truncated zstd stream")
                chunk_in = mv[pos : pos + step]
                pos += len(chunk_in)
                out = d.decompress(chunk_in)
                if out:
                    total += len(out)
                    if total >= limit:
                        raise _Found("opaque", "")
                    parts.append(out)
                if known_size:
                    if step < _CHUNK_SIZE:
                        step = min(_CHUNK_SIZE, step * 2)
                elif len(out) <= 100 * len(chunk_in) and step < _CHUNK_SIZE:
                    step = min(_CHUNK_SIZE, step * 2)
            pos -= len(d.unused_data)
    return b"".join(parts)


def _compress_zstd(data: bytes) -> bytes:
    if _stdlib_zstd is not None:
        return _stdlib_zstd.compress(data)
    if _thirdparty_zstd is not None:
        return _thirdparty_zstd.ZstdCompressor().compress(data)
    raise _Found("opaque", "")


def _read_gzip(
    name: str,
    data: bytes,
    limit: int,
    upstream: set[str],
    budget: _Budget,
    depth: int,
) -> bytes:
    """Strictly decode concatenated RFC 1952 gzip members in O(N) time, inspecting
    FEXTRA/FCOMMENT and rejecting trailing non-gzip bytes."""
    if not data:
        raise EOFError("empty gzip stream")
    mv = memoryview(data)
    n = len(data)
    pos = 0
    parts: list[bytes] = []
    total = 0
    while pos < n:
        if pos + 10 > n or data[pos : pos + 3] != _GZIP_MAGIC:
            raise ValueError("invalid or trailing non-gzip data")
        flg = data[pos + 3]
        if flg & 0xE0:
            raise ValueError("reserved gzip header flags set")
        off = pos + 10
        if flg & 0x04:  # FEXTRA
            if off + 2 > n:
                raise EOFError("truncated gzip FEXTRA")
            xlen = struct.unpack_from("<H", data, off)[0]
            off += 2
            if off + xlen > n:
                raise EOFError("truncated gzip FEXTRA")
            extra = data[off : off + xlen]
            off += xlen
            if extra:
                _scan_gzip_fextra(
                    f"{name}#fextra",
                    extra,
                    upstream,
                    budget,
                    depth,
                    charge=False,
                )
        if flg & 0x08:  # FNAME
            nul = data.find(b"\x00", off)
            if nul < 0:
                raise EOFError("unterminated gzip FNAME")
            fname = data[off:nul]
            off = nul + 1
            if len(fname) > 4096:
                _scan_aux_bytes(
                    f"{name}#fname",
                    fname,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                    charge=False,
                )
        if flg & 0x10:  # FCOMMENT
            nul = data.find(b"\x00", off)
            if nul < 0:
                raise EOFError("unterminated gzip FCOMMENT")
            comment = data[off:nul]
            off = nul + 1
            if comment:
                _scan_text_comment(
                    f"{name}#fcomment",
                    comment,
                    upstream,
                    budget,
                    depth,
                    charge=False,
                )
        if flg & 0x02:  # FHCRC
            if off + 2 > n:
                raise EOFError("truncated gzip FHCRC")
            off += 2
        if off + 8 > n:
            raise EOFError("truncated gzip member")
        budget.take((off - pos) + 8)
        limit = min(limit, budget.left + 1)
        if total >= limit:
            raise _Found("opaque", name)
        z = zlib.decompressobj(zlib.MAX_WBITS | 16)
        step = _CHUNK_INIT
        while not z.eof:
            if pos >= n:
                raise EOFError("truncated gzip member")
            chunk_in = mv[pos : pos + step]
            pos += len(chunk_in)
            if step < _CHUNK_SIZE:
                step = min(_CHUNK_SIZE, step * 2)
            remaining = limit - total
            if remaining <= 0:
                raise _Found("opaque", name)
            out = z.decompress(chunk_in, remaining)
            if out:
                total += len(out)
                parts.append(out)
            if total >= limit and (z.unconsumed_tail or not z.eof):
                raise _Found("opaque", name)
            while z.unconsumed_tail and not z.eof:
                remaining = limit - total
                if remaining <= 0:
                    raise _Found("opaque", name)
                out = z.decompress(z.unconsumed_tail, remaining)
                if out:
                    total += len(out)
                    parts.append(out)
                if total >= limit and (z.unconsumed_tail or not z.eof):
                    raise _Found("opaque", name)
        tail = z.flush()
        if tail:
            total += len(tail)
            parts.append(tail)
        if total >= limit:
            raise _Found("opaque", name)
        pos -= len(z.unused_data)
    return b"".join(parts)


def _read_bz2(data: bytes, limit: int) -> bytes:
    """Strictly decode concatenated bzip2 streams in O(N) time and reject trailing non-bzip2 bytes."""
    if not data:
        raise EOFError("empty bzip2 stream")
    mv = memoryview(data)
    n = len(data)
    pos = 0
    parts: list[bytes] = []
    total = 0
    while pos < n:
        if not _BZIP2.match(data, pos, min(n, pos + 10)):
            raise ValueError("invalid or trailing non-bzip2 data")
        if total >= limit:
            raise _Found("opaque", "")
        d = bz2.BZ2Decompressor()
        step = _CHUNK_INIT
        while not d.eof:
            if pos >= n:
                raise EOFError("truncated bzip2 stream")
            chunk_in = mv[pos : pos + step]
            pos += len(chunk_in)
            if step < _CHUNK_SIZE:
                step = min(_CHUNK_SIZE, step * 2)
            remaining = limit - total
            if remaining <= 0:
                raise _Found("opaque", "")
            out = d.decompress(chunk_in, max_length=remaining)
            if out:
                total += len(out)
                parts.append(out)
            while not d.eof and not d.needs_input:
                remaining = limit - total
                if remaining <= 0:
                    raise _Found("opaque", "")
                more = d.decompress(b"", max_length=remaining)
                if not more:
                    break
                total += len(more)
                parts.append(more)
            if total >= limit:
                raise _Found("opaque", "")
        pos -= len(d.unused_data)
    return b"".join(parts)


def _read_xz(data: bytes, limit: int) -> bytes:
    """Strictly decode concatenated XZ streams in O(N) time and reject trailing non-XZ bytes."""
    if not data:
        raise EOFError("empty xz stream")
    mv = memoryview(data)
    n = len(data)
    pos = 0
    parts: list[bytes] = []
    total = 0
    while pos < n:
        if data[pos : pos + 6] != _XZ_MAGIC:
            raise ValueError("invalid or trailing non-xz data")
        if total >= limit:
            raise _Found("opaque", "")
        d = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        step = _CHUNK_INIT
        while not d.eof:
            if pos >= n:
                raise EOFError("truncated xz stream")
            chunk_in = mv[pos : pos + step]
            pos += len(chunk_in)
            if step < _CHUNK_SIZE:
                step = min(_CHUNK_SIZE, step * 2)
            remaining = limit - total
            if remaining <= 0:
                raise _Found("opaque", "")
            out = d.decompress(chunk_in, max_length=remaining)
            if out:
                total += len(out)
                parts.append(out)
            while not d.eof and not d.needs_input:
                remaining = limit - total
                if remaining <= 0:
                    raise _Found("opaque", "")
                more = d.decompress(b"", max_length=remaining)
                if not more:
                    break
                total += len(more)
                parts.append(more)
            if total >= limit:
                raise _Found("opaque", "")
        pos -= len(d.unused_data)
        # Skip legal XZ Stream Padding (multiples of 4 NUL bytes between or after streams).
        while pos + 65536 <= n and mv[pos : pos + 65536] == _ZERO_CHUNK:
            pos += 65536
        while pos + 4 <= n and data[pos : pos + 4] == b"\x00\x00\x00\x00":
            pos += 4
    return b"".join(parts)


def _read_lzma_alone(data: bytes, limit: int) -> bytes:
    """Strictly decode a single legacy .lzma (FORMAT_ALONE) stream with no trailing bytes."""
    if not data:
        raise EOFError("empty lzma stream")
    mv = memoryview(data)
    n = len(data)
    pos = 0
    d = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    parts: list[bytes] = []
    total = 0
    while pos < n and not d.eof:
        chunk_in = mv[pos : pos + _CHUNK_SIZE]
        pos += len(chunk_in)
        remaining = limit - total
        if remaining <= 0:
            raise _Found("opaque", "")
        out = d.decompress(chunk_in, max_length=min(remaining, _CHUNK_SIZE))
        if out:
            total += len(out)
            parts.append(out)
        while not d.eof and not d.needs_input:
            remaining = limit - total
            if remaining <= 0:
                raise _Found("opaque", "")
            more = d.decompress(b"", max_length=min(remaining, _CHUNK_SIZE))
            if not more:
                break
            total += len(more)
            parts.append(more)
        if total >= limit:
            raise _Found("opaque", "")
    if not d.eof:
        raise EOFError("truncated lzma stream")
    if d.unused_data or pos < n:
        raise ValueError("trailing bytes after lzma stream")
    return b"".join(parts)


def _in_pycache(name: str) -> bool:
    return "__pycache__" in PurePosixPath(name).parts


def _is_tar_header(block: bytes) -> bool:
    """True if a 512-byte block has a valid POSIX/GNU/PAX/V7 tar header checksum."""
    if len(block) < 512:
        return False
    try:
        tarfile.TarInfo.frombuf(block[:512], encoding="utf-8", errors="surrogateescape")
        return True
    except tarfile.HeaderError:
        return False


def _is_tar_bytes(data: bytes) -> bool:
    """True if `data` is a tar stream (USTAR/GNU/PAX/V7), including leading zero blocks."""
    if len(data) < 512:
        return False
    if _is_tar_header(data[:512]):
        return True
    if data[:512] != _ZERO_BLOCK:
        return False
    pos = 512
    total = len(data)
    while pos + 512 <= total and data[pos : pos + 512] == _ZERO_BLOCK:
        pos += 512
    return pos + 512 <= total and _is_tar_header(data[pos : pos + 512])


def _is_tar(head: bytes) -> bool:
    return _is_tar_bytes(head)


def _has_leading_zero_tar(stream: io.BufferedReader) -> bool:
    """True if a stream starting with 512 zero bytes has a valid tar header after zero blocks."""
    stream.seek(0)
    buf = b""
    saw_zero = False
    while True:
        chunk = stream.read(65536)
        if not chunk:
            return False
        if not buf and len(chunk) == 65536 and chunk == _ZERO_CHUNK:
            saw_zero = True
            continue
        buf += chunk
        aligned = (len(buf) // 512) * 512
        pos = 0
        while pos < aligned:
            block = buf[pos : pos + 512]
            if block == _ZERO_BLOCK:
                saw_zero = True
                pos += 512
                continue
            return saw_zero and _is_tar_header(block)
        buf = buf[aligned:]


def _is_archive_bytes(
    data: bytes, name: str = "", budget: _Budget | None = None
) -> bool:
    head = data[:512]
    return (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream_kind(head) is not None
        or _is_tar_bytes(data)
        or (bool(name) and PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES)
        or zipfile.is_zipfile(io.BytesIO(data))
        or _is_lzma_alone_bytes(data, name, budget=budget)
    )


def _is_archive(head: bytes) -> bool:
    return _is_archive_bytes(head)


def _is_archive_stream(
    head: bytes,
    stream: io.BufferedReader,
    name: str = "",
    limit: int | None = None,
    budget: _Budget | None = None,
) -> bool:
    if (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream_kind(head) is not None
        or _is_tar_header(head)
        or (name and PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES)
    ):
        return True
    try:
        if head == _ZERO_BLOCK and _has_leading_zero_tar(stream):
            return True
        if zipfile.is_zipfile(stream):
            return True
        if _looks_like_lzma_alone_header(head):
            cap = (
                budget.left
                if budget is not None and limit is None
                else (_MAX_UNPACKED if limit is None else limit)
            )
            if _probe_lzma_alone_stream(stream, cap, budget=budget):
                return True
        return False
    finally:
        stream.seek(len(head))


def _clone_zipinfo(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    cloned = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
    cloned.compress_type = info.compress_type
    cloned.comment = info.comment
    cloned.extra = info.extra
    cloned.create_system = info.create_system
    cloned.external_attr = info.external_attr
    return cloned


def _clone_tarinfo(info: tarfile.TarInfo) -> tarfile.TarInfo:
    cloned = copy.copy(info)
    cloned.offset = 0
    cloned.offset_data = 0
    cloned.pax_headers = dict(info.pax_headers or {})
    cloned.pax_headers.pop("size", None)
    return cloned


def _scan_aux_bytes(
    name: str,
    data: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    reject_nonempty: bool = False,
    charge: bool = True,
) -> None:
    """Inspect archive metadata, gaps, or trailing bytes for copies, binaries, or hidden archives."""
    if not data:
        return
    if charge:
        budget.take(len(data))
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("opaque" if reject_nonempty else "compiled", name)
    if _is_archive_bytes(data, budget=budget):
        try:
            cleaned = _scan_archive(name, data, upstream, budget, depth + 1)
        except _Found as found:
            if found.kind == "copy":
                raise
            raise _Found("opaque" if reject_nonempty else found.kind, name) from None
        if cleaned is not None or reject_nonempty:
            raise _Found("opaque", name)
    if reject_nonempty:
        raise _Found("opaque", name)


def _parse_gzip_fextra_subfields(extra: bytes) -> list[bytes] | None:
    """Parse RFC 1952 §2.3.1.1 FEXTRA subfields (SI1, SI2, LEN, payload)."""
    pos = 0
    n = len(extra)
    payloads: list[bytes] = []
    while pos < n:
        if pos + 4 > n:
            return None
        if extra[pos + 1] == 0:
            return None
        slen = struct.unpack_from("<H", extra, pos + 2)[0]
        pos += 4
        if pos + slen > n:
            return None
        payloads.append(extra[pos : pos + slen])
        pos += slen
    return payloads


def _scan_gzip_fextra(
    name: str,
    extra: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
) -> None:
    """Allow clean RFC 1952 FEXTRA metadata (up to the uint16 XLEN bound); reject suspicious payloads."""
    if not extra:
        return
    try:
        _scan_aux_bytes(
            name,
            extra,
            upstream,
            budget,
            depth,
            reject_nonempty=False,
            charge=charge,
        )
    except _Found as found:
        if found.kind == "copy":
            raise
        raise _Found("opaque", name) from None
    if any(sig in extra for sig in (*_COMPILED, _PYC_MAGIC)) or _is_archive_bytes(
        extra, budget=budget
    ):
        raise _Found("opaque", name)
    subfields = _parse_gzip_fextra_subfields(extra)
    if subfields is not None:
        for payload in subfields:
            if not payload:
                continue
            try:
                _scan_aux_bytes(
                    name,
                    payload,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=False,
                    charge=False,
                )
            except _Found as found:
                if found.kind == "copy":
                    raise
                raise _Found("opaque", name) from None
            if _is_archive_bytes(payload, budget=budget):
                raise _Found("opaque", name)
        return
    if b"\x00" in extra:
        raise _Found("opaque", name)
    try:
        decoded = extra.decode("utf-8")
    except UnicodeDecodeError:
        raise _Found("opaque", name) from None
    if any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in decoded):
        raise _Found("opaque", name)


def _scan_text_metadata(
    name: str,
    raw: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
    max_bytes: int | None = None,
) -> None:
    """Validate clean UTF-8 archive metadata while screening for copies, binaries,
    embedded archives, NUL bytes, control characters, and optional length limits."""
    if not raw:
        return
    try:
        _scan_aux_bytes(
            name,
            raw,
            upstream,
            budget,
            depth,
            reject_nonempty=False,
            charge=charge,
        )
    except _Found as found:
        if found.kind == "copy":
            raise
        raise _Found("opaque", name) from None
    if (max_bytes is not None and len(raw) > max_bytes) or b"\x00" in raw:
        raise _Found("opaque", name)
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Found("opaque", name) from None
    if any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in decoded):
        raise _Found("opaque", name)


def _scan_text_comment(
    name: str,
    comment: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
) -> None:
    """Allow clean UTF-8 metadata comments up to 64 KiB while screening for copies, binaries,
    embedded archives, NUL bytes, control characters, or oversized payloads."""
    _scan_text_metadata(
        name,
        comment,
        upstream,
        budget,
        depth,
        charge=charge,
        max_bytes=_MAX_COMMENT_BYTES,
    )


def _scan_zip_comment(
    name: str,
    comment: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
) -> None:
    _scan_text_comment(name, comment, upstream, budget, depth, charge=charge)


def _scan_zip_extra(
    name: str,
    extra: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
) -> None:
    if not extra:
        return
    if charge:
        budget.take(len(extra))
    if upstream and len(extra) <= _MAX_SOURCE_BYTES and fingerprint(extra) in upstream:
        raise _Found("copy", name)
    if extra.startswith(_COMPILED) or _is_bytecode(name, extra[:8]):
        raise _Found("opaque", name)
    pos = 0
    total = len(extra)
    while pos < total:
        if pos + 4 > total:
            raise _Found("opaque", name)
        header_id, sub_len = struct.unpack_from("<HH", extra, pos)
        pos += 4
        if pos + sub_len > total:
            raise _Found("opaque", name)
        payload = extra[pos : pos + sub_len]
        pos += sub_len
        if header_id == 0x6375:
            # Info-ZIP Unicode Comment Extra Field: 1-byte version (1) + 4-byte CRC32 + UTF-8 comment
            if sub_len >= 5 and payload[0] == 1:
                _scan_text_comment(
                    f"{name}#0x6375",
                    payload[5:],
                    upstream,
                    budget,
                    depth,
                    charge=False,
                )
            else:
                _scan_aux_bytes(
                    f"{name}#0x6375",
                    payload,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                    charge=False,
                )
            continue
        if header_id == 0x7075:
            # Info-ZIP Unicode Path Extra Field: 1-byte version (1) + 4-byte CRC32 + UTF-8 path
            if sub_len >= 5 and payload[0] == 1:
                _scan_text_comment(
                    f"{name}#0x7075",
                    payload[5:],
                    upstream,
                    budget,
                    depth,
                    charge=False,
                )
            else:
                _scan_aux_bytes(
                    f"{name}#0x7075",
                    payload,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                    charge=False,
                )
            continue
        if header_id not in _SAFE_ZIP_EXTRA_IDS or sub_len > 64:
            _scan_aux_bytes(
                f"{name}#0x{header_id:04x}",
                payload,
                upstream,
                budget,
                depth,
                reject_nonempty=True,
                charge=False,
            )


def _check_pax_headers(
    name: str,
    headers: dict[str, str],
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    charge: bool = True,
) -> None:
    for key, val in headers.items():
        raw = val.encode("utf-8", "surrogateescape")
        if key == "comment":
            _scan_text_comment(
                f"{name}#pax:{key}", raw, upstream, budget, depth, charge=charge
            )
        elif key in _SAFE_PAX_KEYS:
            _scan_text_metadata(
                f"{name}#pax:{key}",
                raw,
                upstream,
                budget,
                depth,
                charge=charge,
                max_bytes=None,
            )
        else:
            _scan_aux_bytes(
                f"{name}#pax:{key}",
                raw,
                upstream,
                budget,
                depth,
                reject_nonempty=True,
                charge=charge,
            )


def _scan_member(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    budget.take(len(data))
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("compiled", name)
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if _is_archive_bytes(data, name, budget=budget):
        return _scan_archive(name, data, upstream, budget, depth + 1)
    return None


def _is_valid_empty_zip_dir_stream(compress_type: int, comp_bytes: bytes) -> bool:
    """True iff `comp_bytes` is a bounded, valid empty compressed stream with no trailing bytes."""
    if len(comp_bytes) > _MAX_EMPTY_ZIP_DIR_BYTES:
        return False
    try:
        if compress_type == zipfile.ZIP_STORED:
            return comp_bytes == b""
        if compress_type == zipfile.ZIP_DEFLATED:
            zd = zlib.decompressobj(-zlib.MAX_WBITS)
            return (
                not zd.decompress(comp_bytes, 1)
                and zd.eof
                and not zd.unused_data
                and not zd.flush()
            )
        if compress_type == zipfile.ZIP_BZIP2:
            bd = bz2.BZ2Decompressor()
            return (
                not bd.decompress(comp_bytes, max_length=1)
                and bd.eof
                and not bd.unused_data
            )
        if compress_type == zipfile.ZIP_LZMA:
            if len(comp_bytes) < 9:
                return False
            _, _, props_len = struct.unpack_from("<BBH", comp_bytes, 0)
            if props_len != 5 or 4 + props_len >= len(comp_bytes):
                return False
            props = lzma._decode_filter_properties(
                lzma.FILTER_LZMA1, comp_bytes[4 : 4 + props_len]
            )
            ld = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[props])
            return (
                not ld.decompress(comp_bytes[4 + props_len :], max_length=1)
                and ld.eof
                and not ld.unused_data
            )
        if compress_type == _ZIP_ZSTANDARD:
            if not comp_bytes.startswith(_ZSTD):
                return False
            if _stdlib_zstd is not None:
                zsd = _stdlib_zstd.ZstdDecompressor()
                return (
                    not zsd.decompress(comp_bytes, max_length=1)
                    and zsd.eof
                    and not zsd.unused_data
                )
            if _thirdparty_zstd is not None:
                dctx = _thirdparty_zstd.ZstdDecompressor()
                if dctx.decompress(comp_bytes, max_output_size=1):
                    return False
                zsd = dctx.decompressobj()
                return (
                    not zsd.decompress(comp_bytes) and zsd.eof and not zsd.unused_data
                )
            return False
    except Exception:  # noqa: BLE001 - corrupt stream falls through to strict rejection
        return False
    return False


def _match_data_descriptor(
    data: bytes,
    data_end: int,
    next_off: int,
    start_dir: int,
    info: zipfile.ZipInfo,
) -> int:
    """Return the end offset after a ZIP/ZIP64 data descriptor, preferring ZIP64 and
    exact alignment with `next_off` so streaming ZIP64 empty files do not leave a false gap."""
    matches: list[int] = []
    if data[data_end : data_end + 4] == b"PK\x07\x08":
        if data_end + 24 <= start_dir:
            crc, csz64, usz64 = struct.unpack_from("<IQQ", data, data_end + 4)
            if (
                crc == info.CRC
                and csz64 == info.compress_size
                and usz64 == info.file_size
            ):
                matches.append(data_end + 24)
        if data_end + 16 <= start_dir:
            crc, csz, usz = struct.unpack_from("<III", data, data_end + 4)
            if (
                crc == info.CRC
                and csz == (info.compress_size & 0xFFFFFFFF)
                and usz == (info.file_size & 0xFFFFFFFF)
            ):
                matches.append(data_end + 16)
    if data_end + 20 <= start_dir:
        crc, csz64, usz64 = struct.unpack_from("<IQQ", data, data_end)
        if crc == info.CRC and csz64 == info.compress_size and usz64 == info.file_size:
            matches.append(data_end + 20)
    if data_end + 12 <= start_dir:
        crc, csz, usz = struct.unpack_from("<III", data, data_end)
        if (
            crc == info.CRC
            and csz == (info.compress_size & 0xFFFFFFFF)
            and usz == (info.file_size & 0xFFFFFFFF)
        ):
            matches.append(data_end + 12)
    if next_off in matches:
        return next_off
    return matches[0] if matches else data_end


def _scan_zip_bytes(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    with zipfile.ZipFile(io.BytesIO(data), "r") as z:
        infos = z.infolist()
        start_dir = z.start_dir
        endrec = zipfile._EndRecData(io.BytesIO(data))
        if not endrec or start_dir < 0 or start_dir > len(data):
            raise _Found("opaque", name)
        eocd_loc = endrec[zipfile._ECD_LOCATION]
        cd_size = endrec[zipfile._ECD_SIZE]
        cd_end = start_dir + cd_size
        if cd_end > eocd_loc or eocd_loc > len(data):
            raise _Found("opaque", name)
        if cd_end < eocd_loc:
            _scan_aux_bytes(
                f"{name}#cd-gap",
                data[cd_end:eocd_loc],
                upstream,
                budget,
                depth,
                reject_nonempty=True,
            )
        if data[eocd_loc : eocd_loc + 4] == b"PK\x05\x06":
            if eocd_loc + 22 > len(data):
                raise _Found("opaque", name)
            comment_len = struct.unpack_from("<H", data, eocd_loc + 20)[0]
            eocd_end = eocd_loc + 22 + comment_len
        elif data[eocd_loc : eocd_loc + 4] == b"PK\x06\x06":
            if eocd_loc + 12 > len(data):
                raise _Found("opaque", name)
            zip64_size = struct.unpack_from("<Q", data, eocd_loc + 4)[0]
            if zip64_size < 44:
                raise _Found("opaque", name)
            zip64_end = eocd_loc + 12 + zip64_size
            std_eocd = zip64_end + 20
            if (
                std_eocd + 22 > len(data)
                or data[zip64_end : zip64_end + 4] != b"PK\x06\x07"
                or data[std_eocd : std_eocd + 4] != b"PK\x05\x06"
            ):
                raise _Found("opaque", name)
            if zip64_size > 44:
                _scan_aux_bytes(
                    f"{name}#zip64-ext",
                    data[eocd_loc + 56 : zip64_end],
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                    charge=False,
                )
            comment_len = struct.unpack_from("<H", data, std_eocd + 20)[0]
            eocd_end = std_eocd + 22 + comment_len
        else:
            raise _Found("opaque", name)
        if eocd_end > len(data):
            raise _Found("opaque", name)
        if eocd_end < len(data):
            _scan_aux_bytes(
                f"{name}#trailing",
                data[eocd_end:],
                upstream,
                budget,
                depth,
                reject_nonempty=True,
                charge=False,
            )
        _scan_zip_comment(
            f"{name}#comment", z.comment, upstream, budget, depth, charge=False
        )

        prefix_end = min((info.header_offset for info in infos), default=start_dir)
        if prefix_end < 0 or prefix_end > start_dir:
            raise _Found("opaque", name)
        prefix = data[:prefix_end] if prefix_end > 0 else b""
        compiled_prefix = False
        prefix_changed = False
        if prefix:
            budget.take(len(prefix))
            if prefix.startswith(_COMPILED) or _is_bytecode(name, prefix[:8]):
                compiled_prefix = True
            elif (
                upstream
                and len(prefix) <= _MAX_SOURCE_BYTES
                and fingerprint(prefix) in upstream
            ):
                raise _Found("copy", name)
            elif _is_archive_bytes(prefix, budget=budget):
                try:
                    prefix_cleaned = _scan_archive(
                        f"{name}#prefix", prefix, upstream, budget, depth + 1
                    )
                except _Found as found:
                    if found.kind == "compiled":
                        compiled_prefix = True
                    else:
                        raise
                else:
                    if prefix_cleaned is not None:
                        prefix = prefix_cleaned
                        prefix_changed = True
            elif b"\x00" in prefix:
                raise _Found("opaque", name)

        # Verify local header spans against start_dir: no overlaps, no unreferenced gaps,
        # and inspect both local and central directory extra/comment metadata.
        spans: list[tuple[int, int]] = []
        total_compressed = 0
        sorted_infos = sorted(infos, key=lambda x: x.header_offset)
        for pos_idx, info in enumerate(sorted_infos):
            off = info.header_offset
            next_off = (
                sorted_infos[pos_idx + 1].header_offset
                if pos_idx + 1 < len(sorted_infos)
                else start_dir
            )
            if off < prefix_end or off + 30 > start_dir or data[off : off + 4] != _ZIP:
                raise _Found("opaque", name)
            local_hdr = struct.unpack_from("<HHHHHIIIHH", data, off + 4)
            flag_bits = local_hdr[1]
            fname_len = local_hdr[8]
            local_extra_len = local_hdr[9]
            local_extra_start = off + 30 + fname_len
            local_extra_end = local_extra_start + local_extra_len
            data_end = local_extra_end + info.compress_size
            if local_extra_end > start_dir or data_end > start_dir:
                raise _Found("opaque", name)
            _scan_zip_extra(
                f"{name}/{info.filename}#local-extra",
                data[local_extra_start:local_extra_end],
                upstream,
                budget,
                depth,
                charge=False,
            )
            _scan_zip_extra(
                f"{name}/{info.filename}#extra",
                info.extra,
                upstream,
                budget,
                depth,
                charge=False,
            )
            _scan_zip_comment(
                f"{name}/{info.filename}#comment",
                info.comment,
                upstream,
                budget,
                depth,
                charge=False,
            )
            span_end = (
                _match_data_descriptor(data, data_end, next_off, start_dir, info)
                if flag_bits & 0x08
                else data_end
            )
            spans.append((off, span_end))
            total_compressed += info.compress_size

        cursor = prefix_end
        for s_start, s_end in spans:
            if s_start < cursor:
                raise _Found("opaque", name)
            if s_start > cursor:
                _scan_aux_bytes(
                    f"{name}#gap",
                    data[cursor:s_start],
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                )
            cursor = s_end
        if cursor < start_dir:
            _scan_aux_bytes(
                f"{name}#gap",
                data[cursor:start_dir],
                upstream,
                budget,
                depth,
                reject_nonempty=True,
            )
        framing = max(0, (len(data) - prefix_end) - total_compressed)
        if framing:
            budget.take(framing)

        bad_indices: set[int] = set()
        replacements: dict[int, bytes] = {}
        has_clean_file = False
        for idx, info in enumerate(infos):
            if info.is_dir():
                if info.file_size > budget.left:
                    raise _Found("opaque", info.filename)
                if info.file_size != 0 or info.compress_size != 0:
                    if (
                        info.file_size == 0
                        and info.CRC == 0
                        and info.compress_size <= _MAX_EMPTY_ZIP_DIR_BYTES
                    ):
                        off = info.header_offset
                        fname_len, local_extra_len = struct.unpack_from(
                            "<HH", data, off + 26
                        )
                        comp_start = off + 30 + fname_len + local_extra_len
                        comp_bytes = data[comp_start : comp_start + info.compress_size]
                        if _is_valid_empty_zip_dir_stream(
                            info.compress_type, comp_bytes
                        ):
                            continue
                    with z.open(info) as mf:
                        dir_data = mf.read(budget.left + 1)
                    if len(dir_data) > budget.left:
                        raise _Found("opaque", info.filename)
                    if dir_data:
                        _scan_aux_bytes(
                            f"{name}/{info.filename}",
                            dir_data,
                            upstream,
                            budget,
                            depth,
                            reject_nonempty=True,
                        )
                    raise _Found("opaque", info.filename)
                continue
            if info.file_size > budget.left:
                raise _Found("opaque", info.filename)
            with z.open(info) as mf:
                member_data = mf.read(budget.left + 1)
            if len(member_data) > budget.left:
                raise _Found("opaque", info.filename)
            try:
                cleaned = _scan_member(
                    f"{name}/{info.filename}", member_data, upstream, budget, depth
                )
            except _Found as found:
                if found.kind == "compiled":
                    bad_indices.add(idx)
                    continue
                raise
            has_clean_file = True
            if cleaned is not None:
                replacements[idx] = cleaned
        if compiled_prefix:
            raise _Found("compiled", name)
        if not bad_indices and not replacements and not prefix_changed:
            return None
        if not has_clean_file:
            raise _Found("compiled", name)
        out_buf = io.BytesIO()
        if prefix:
            out_buf.write(prefix)
        with zipfile.ZipFile(out_buf, "w") as zout:
            if z.comment:
                zout.comment = z.comment
            for idx, info in enumerate(infos):
                if idx in bad_indices or _in_pycache(info.filename):
                    continue
                cloned = _clone_zipinfo(info)
                if info.is_dir():
                    zout.writestr(cloned, b"")
                else:
                    payload = replacements[idx] if idx in replacements else z.read(info)
                    zout.writestr(cloned, payload)
        return out_buf.getvalue()


def _scan_tar_bytes(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    mv = memoryview(data)
    pos = 0
    total = len(data)
    saw_tar = False
    stream_idx = 0
    bad_keys: set[tuple[int, int]] = set()
    replacements: dict[tuple[int, int], bytes] = {}
    has_clean_file = False
    while pos < total:
        zero_start = pos
        while pos + 512 <= total and mv[pos : pos + 512] == _ZERO_BLOCK:
            pos += 512
        if pos > zero_start:
            budget.take(pos - zero_start)
        if pos >= total:
            break
        if total - pos < 512:
            if any(mv[pos:]):
                raise _Found("opaque", name)
            budget.take(total - pos)
            break
        stream = _MemorySliceIO(mv, pos)
        with tarfile.open(fileobj=stream, mode="r:", ignore_zeros=False) as t:
            global_pax = dict(t.pax_headers or {})
            if global_pax:
                _check_pax_headers(
                    name, global_pax, upstream, budget, depth, charge=False
                )
            found_member = False
            charged_in_stream = 0
            for member_idx, m in enumerate(t):
                found_member = True
                saw_tar = True
                if m.pax_headers:
                    member_pax = {
                        k: v for k, v in m.pax_headers.items() if global_pax.get(k) != v
                    }
                    if member_pax:
                        _check_pax_headers(
                            f"{name}/{m.name}",
                            member_pax,
                            upstream,
                            budget,
                            depth,
                            charge=False,
                        )
                if (
                    m.type not in _SAFE_TAR_TYPES
                    or m.issparse()
                    or (m.type not in _SAFE_TAR_REG_TYPES and m.size != 0)
                ):
                    raise _Found("opaque", f"{name}/{m.name}")
                pad = (-m.size) % 512 if m.isfile() else 0
                frame = 512 + pad
                budget.take(frame)
                charged_in_stream += frame
                if m.isfile():
                    if m.size > budget.left:
                        raise _Found("opaque", m.name)
                    ef = t.extractfile(m)
                    if ef is None:
                        raise _Found("opaque", f"{name}/{m.name}")
                    member_data = ef.read(budget.left + 1)
                    if len(member_data) > budget.left:
                        raise _Found("opaque", m.name)
                    charged_in_stream += len(member_data)
                    try:
                        cleaned = _scan_member(
                            f"{name}/{m.name}", member_data, upstream, budget, depth
                        )
                    except _Found as found:
                        if found.kind == "compiled":
                            bad_keys.add((stream_idx, member_idx))
                            continue
                        raise
                    has_clean_file = True
                    if cleaned is not None:
                        replacements[(stream_idx, member_idx)] = cleaned
            if not found_member or t.offset <= 0:
                raise _Found("opaque", name)
            overhead = t.offset - charged_in_stream
            if overhead > 0:
                budget.take(overhead)
            pos += t.offset
            stream_idx += 1
    if not saw_tar:
        raise _Found("opaque", name)
    if not bad_keys and not replacements:
        return None
    if not has_clean_file:
        raise _Found("compiled", name)
    # Second pass: rewrite the tar stream omitting compiled/bytecode members.
    out_buf = io.BytesIO()
    with tarfile.open(fileobj=out_buf, mode="w:", format=tarfile.PAX_FORMAT) as tout:
        pos = 0
        stream_idx = 0
        while pos < total:
            while pos + 512 <= total and mv[pos : pos + 512] == _ZERO_BLOCK:
                pos += 512
            if pos >= total or total - pos < 512:
                break
            stream = _MemorySliceIO(mv, pos)
            with tarfile.open(fileobj=stream, mode="r:", ignore_zeros=False) as t:
                for member_idx, m in enumerate(t):
                    key = (stream_idx, member_idx)
                    if key in bad_keys or _in_pycache(m.name):
                        continue
                    cloned = _clone_tarinfo(m)
                    if m.isfile():
                        if key in replacements:
                            payload = replacements[key]
                        else:
                            ef = t.extractfile(m)
                            if ef is None:
                                continue
                            payload = ef.read()
                        cloned.size = len(payload)
                        tout.addfile(cloned, io.BytesIO(payload))
                    else:
                        tout.addfile(cloned)
                pos += t.offset
                stream_idx += 1
    return out_buf.getvalue()


def _scan_stream_payload(
    name: str,
    inner: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    compressor,
) -> bytes | None:
    if len(inner) > budget.left:
        raise _Found("opaque", name)
    if _is_tar_bytes(inner):
        cleaned = _scan_tar_bytes(name, inner, upstream, budget, depth)
        return None if cleaned is None else compressor(cleaned)
    inner_name = name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
    cleaned = _scan_member(inner_name, inner, upstream, budget, depth)
    return None if cleaned is None else compressor(cleaned)


def _scan_archive(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    """Scan an archive with bounded reads; raise _Found on binaries, copies, or bombs.

    Returns:
        None if the archive is clean and may be kept verbatim, or replacement archive bytes
        if compiled/bytecode members were stripped while retaining clean source members.
    """
    if depth > _MAX_DEPTH or data.startswith(_OPAQUE):
        raise _Found("opaque", name)
    try:
        if _is_zstd(data[:4]):
            inner = _read_zstd(data, budget.left + 1)
            return _scan_stream_payload(
                name, inner, upstream, budget, depth, _compress_zstd
            )
        kind = _stream_kind(data)
        if kind == "gzip":
            inner = _read_gzip(name, data, budget.left + 1, upstream, budget, depth)
            return _scan_stream_payload(
                name, inner, upstream, budget, depth, gzip.compress
            )
        if kind == "xz":
            inner = _read_xz(data, budget.left + 1)
            return _scan_stream_payload(
                name, inner, upstream, budget, depth, lzma.compress
            )
        if kind == "bz2":
            inner = _read_bz2(data, budget.left + 1)
            return _scan_stream_payload(
                name, inner, upstream, budget, depth, bz2.compress
            )
        if _is_tar_bytes(data):
            return _scan_tar_bytes(name, data, upstream, budget, depth)
        has_lzma_suffix = bool(name) and (
            PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES
        )
        if not has_lzma_suffix and (
            data.startswith(_ZIP) or zipfile.is_zipfile(io.BytesIO(data))
        ):
            return _scan_zip_bytes(name, data, upstream, budget, depth)
        if has_lzma_suffix or _looks_like_lzma_alone_header(data):
            if budget.probe_left < 0:
                raise _Found("opaque", name)
            inner = _read_lzma_alone(data, budget.left + 1)
            return _scan_stream_payload(
                name,
                inner,
                upstream,
                budget,
                depth,
                lambda b: lzma.compress(b, format=lzma.FORMAT_ALONE),
            )
        if data.startswith(_ZIP) or zipfile.is_zipfile(io.BytesIO(data)):
            return _scan_zip_bytes(name, data, upstream, budget, depth)
    except _Found:
        raise
    except Exception:  # noqa: BLE001 - unreadable or malformed archive rejects the build
        raise _Found("opaque", name)
    return None


def prepare_source(root: Path) -> str | None:
    """Remove native build products and Python bytecode, and screen source and archives.

    Args:
        root: Delivered source tree, before the build user can run any command.

    Returns:
        A build rejection for copied upstream code, unsupported/unreadable archives,
        or unsupported special files. Otherwise returns None. Regular scripts, clean
        supported archives (tar, zip, gzip, bzip2, xz, zstd), and in-tree source links
        are retained.
    """
    upstream = _upstream(root)
    resolved_root = root.resolve()
    archive_budget = _Budget()
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except FileNotFoundError:
            continue  # inside a __pycache__ directory removed above
        mode = st.st_mode
        if stat.S_ISLNK(mode):
            try:
                target = path.resolve()
            except (OSError, RuntimeError):
                return f"invalid source link: {path.relative_to(root)}"
            if not target.is_relative_to(resolved_root):
                return f"source link leaves submission: {path.relative_to(root)}"
            continue
        if stat.S_ISDIR(mode):
            if path.name == "__pycache__":
                shutil.rmtree(path)
            continue
        if not stat.S_ISREG(mode):
            return f"expected a regular source file: {path.relative_to(root)}"
        is_compiled = False
        is_archive = False
        data: bytes | None = None
        content: bytes | None = None
        with path.open("rb") as stream:
            head = stream.read(512)
            if head.startswith(_COMPILED) or _is_bytecode(path.name, head):
                is_compiled = True
            elif _is_archive_stream(head, stream, path.name, budget=archive_budget):
                is_archive = True
                if st.st_size <= archive_budget.left:
                    stream.seek(0)
                    data = stream.read()
            elif upstream and st.st_size <= _MAX_SOURCE_BYTES:
                content = head + stream.read()
        if is_compiled:
            path.unlink()
            continue
        if is_archive:
            rel = str(path.relative_to(root))
            if data is None:
                return f"unsupported or unreadable archive: {rel}"
            try:
                cleaned = _scan_archive(rel, data, upstream, archive_budget, 1)
            except _Found as found:
                if found.kind == "copy":
                    return f"source matches an upstream OpenFOAM implementation: {found.name}"
                if found.kind == "opaque":
                    return f"unsupported or unreadable archive: {found.name or rel}"
                path.unlink()
            else:
                if cleaned is not None:
                    path.write_bytes(cleaned)
            continue
        if content is not None and _copied(path, content, upstream):
            return f"source matches an upstream OpenFOAM implementation: {path.relative_to(root)}"
    return None


def copied_source(root: Path) -> str | None:
    """Screen the tree again after compile.sh, which may have unpacked or written source.

    Returns:
        A build rejection for copied upstream code, otherwise None.
    """
    upstream = _upstream(root)
    if not upstream:
        return None
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(st.st_mode) and _copied(path, None, upstream):
            return f"source matches an upstream OpenFOAM implementation: {path.relative_to(root)}"
    return None


def _upstream(root: Path) -> set[str]:
    if _is_reference(root):
        return set()
    return set(_FINGERPRINTS.read_text().splitlines())


def _copied(path: Path, content: bytes | None, upstream: set[str]) -> bool:
    """Whether a file, of any name (a copied header may be renamed), is upstream source."""
    if not upstream or path.stat().st_size > _MAX_SOURCE_BYTES:
        return False
    return fingerprint(path.read_bytes() if content is None else content) in upstream


def _is_reference(root: Path) -> bool:
    """The submission is the reference solution of this bundle."""
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    expected = _REFERENCE.read_text().strip()
    if not expected:
        return False
    digest = hashlib.sha256(key.read_bytes()).hexdigest()
    return hmac.compare_digest(digest, expected)

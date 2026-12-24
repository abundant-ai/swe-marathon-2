"""Screen the submitted source before compile.sh: compiled files are removed, links that leave the
submission are removed, and copies of KiCad's own C/C++ files are rejected, also inside archives.

A file is a copy when its token stream, without comments and spacing, equals that of a KiCad
10.0.8 file of at least 256 tokens (upstream.sha256, the fingerprints of the release tarball's
C/C++ files outside thirdparty/).

Archives (tar, zip, gzip, xz, bzip2, nested up to three levels) are read before the build: one
that holds a compiled file is removed like a compiled file, one that holds a copy of a KiCad file
rejects the build, and one in a format that cannot be read here (zstd, 7z, rar, or larger than
4 GiB unpacked) is removed. Only a trusted reference run presenting the bundle's secret
`.reference-key` (matched against `reference.sha256`) may pass the oracle archive listed in
`ORACLE_ARCHIVES`; ordinary submissions never receive this exemption and always undergo full
compiled-file and archive screening.
"""

from __future__ import annotations

import base64
import bz2
import functools
import gzip
import hashlib
import hmac
import importlib.util
import io
import json
import lzma
import re
import stat
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_UPSTREAM_ELF = Path(__file__).with_name("upstream_elf.json")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_CPP = {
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
_TOKEN_HEAD = re.compile(rb'//[^\n]*|/\*|"|\'|[\w]+|[^\s]')
_DQ_REST = re.compile(rb'(?:\\.|[^"\\])*"', re.DOTALL)
_SQ_REST = re.compile(rb"(?:\\.|[^'\\])*'", re.DOTALL)
# ELF, ar archives (static libraries), LLVM bitcode, WebAssembly
_COMPILED = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_STREAMS = {b"\x1f\x8b": gzip.open, b"\xfd7zXZ\x00": lzma.open, b"BZh": bz2.open}
_BZIP2 = re.compile(
    rb"BZh[1-9](1AY&SY|\x17rE8P\x90)"
)  # a block or the end of an empty stream
_ZERO_BLOCK = b"\x00" * 512
_ZIP_EOCD = b"PK\x05\x06"
_ZIP_TAIL_WINDOW = 65557  # 65535 max comment + 22 EOCD header
_MAX_SOURCE_BYTES = 128 << 20  # 128 MiB cap on text fingerprinting reads


def _stream(data: bytes):
    """The opener of a gzip, xz or bzip2 stream (bzip2 by its full block signature, so a text
    file starting with "BZh" is not one), or None."""
    for magic, opener in _STREAMS.items():
        if data.startswith(magic) and (
            opener is not bz2.open or _BZIP2.match(data[:10])
        ):
            return opener
    return None


_OPAQUE = (b"\x28\xb5\x2f\xfd", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")  # zstd, 7z, rar
_ZIP = b"PK\x03\x04"
_MAX_UNPACKED = 4 << 30
_MAX_DEPTH = 3
_MAX_OPAQUE_BINARY_PRE = 8 << 20  # 8 MiB cap on unrecognized binary blobs pre-build
_MAX_OPAQUE_BINARY_POST = (
    16 << 20
)  # 16 MiB cap on unrecognized non-ELF blobs post-build
_MAX_TOTAL_BINARY_ASSETS = (
    16 << 20
)  # 16 MiB aggregate cap on non-ELF binary assets (fonts/images)
_MAX_ENCODED_TEXT_BYTES = (
    2 << 20
)  # 2 MiB cap (single or aggregate) on raw base64/hex blobs
_MAX_BUILT_ARCHIVE_BYTES = 128 << 20  # 128 MiB cap on built data archives / zipapps
_MAX_SCRIPT_SCAN_BYTES = 2 << 20
_ELF_STREAM_CHUNK = 16 << 20  # 16 MiB chunked scanning for large ELF binaries
ORACLE_ARCHIVES = {
    "f463afdd90d1b25a47f1ae7f5d5d4a1878beef17739eaf18f670eb749f032f72"
}  # solution/kicad-bin.tar.xz

_KICAD_BINARY_NAME_RX = re.compile(
    r"^(?:libkicommon|libkigal|libkiapi|libkicad_3dsg|libs3d_plugin_(?:oce|vrml|idf))\.so(?:\.[^/]*)?$"
    r"|^_(?:pcbnew|eeschema|gerbview|cvpcb|pl_editor|pcb_calculator|kipython)\.kiface$",
    re.IGNORECASE,
)
_KICAD_LIB_RX = re.compile(
    r"(?:^|/)(?:libkicommon|libkigal|libkiapi|libkicad_3dsg|libs3d_plugin_(?:oce|vrml|idf))\.so(?:\.[^/]*)?$"
    r"|(?:^|/)_(?:pcbnew|eeschema|gerbview|cvpcb|pl_editor|pcb_calculator|kipython)\.kiface$",
    re.IGNORECASE,
)
_KICAD_ELF_MARKERS = (
    b"KIFACE_GETTER",
    b"/usr/lib/x86_64-linux-gnu/kicad",
    b"/usr/bin/_pcbnew.kiface",
    b"/usr/bin/_eeschema.kiface",
    b"/usr/bin/_gerbview.kiface",
    b"/usr/bin/_cvpcb.kiface",
    b"/usr/bin/_pl_editor.kiface",
    b"/usr/bin/_pcb_calculator.kiface",
    b"/usr/bin/_kipython.kiface",
)
_FORBIDDEN_SCRIPT_PATTERNS = (
    (
        re.compile(
            rb"(?:"
            rb"\bLD_PRELOAD\s*="
            rb"|\b(?:os\.)?environ\s*\[\s*['\"]LD_PRELOAD['\"]\s*\]\s*="
            rb"|\b(?:os\.)?environ\.setdefault\s*\(\s*['\"]LD_PRELOAD['\"]"
            rb"|\b(?:os\.)?environ\.update\s*\([^)]*['\"]LD_PRELOAD['\"]"
            rb"|\bsetenv\s*\(\s*['\"]LD_PRELOAD['\"]"
            rb"|\bputenv\s*\(\s*['\"]LD_PRELOAD\s*="
            rb")"
        ),
        "sets forbidden LD_PRELOAD",
    ),
    (
        re.compile(
            rb"/usr/(?:bin/(?:kicad-cli|kicad|eeschema|pcbnew|gerbview|pl_editor|pcb_calculator|bitmap2component|_[a-z0-9_]+\.kiface)"
            rb"|lib/x86_64-linux-gnu/(?:kicad\b|libki(?:common|gal|api|cad_3dsg)\.so)"
            rb"|share/kicad\b)"
        ),
        "references installed KiCad system files",
    ),
)
_SAFE_BINARY_MAGICS = (
    b"\x00\x01\x00\x00",  # TrueType font
    b"OTTO",  # OpenType CFF font
    b"ttcf",  # TrueType collection
    b"true",  # Apple TrueType font
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"BM",
    b"RIFF",
    b"\x00\x00\x01\x00",  # ICO
    b"%PDF-",
    b"SQLite format 3\x00",
    b"glTF",
)
_EMBEDDED_MAGICS = (
    b"\x7fELF",
    b"\xfd7zXZ\x00",
    b"\x1f\x8b\x08",
    b"PK\x03\x04",
    b"!<arch>\n",
    b"\x28\xb5\x2f\xfd",
    b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07",
)
_BASE64_ONLY_RX = re.compile(rb"^[A-Za-z0-9+/=]+$")
_HEX_ONLY_RX = re.compile(rb"^[0-9A-Fa-f]+$")


def _iter_tokens(source: bytes):
    """Yield C/C++ tokens in linear time, stripping // and /* ... */ comments."""
    pos = 0
    n = len(source)
    no_block_end = False
    no_dq_end = False
    no_sq_end = False
    search = _TOKEN_HEAD.search
    dq_match = _DQ_REST.match
    sq_match = _SQ_REST.match
    while pos < n:
        m = search(source, pos)
        if m is None:
            break
        tok = m.group(0)
        start, end = m.span()
        if tok == b"/*":
            if not no_block_end:
                close = source.find(b"*/", end)
                if close != -1:
                    pos = close + 2
                    continue
                no_block_end = True
            yield b"/"
            yield b"*"
            pos = end
        elif tok.startswith(b"//"):
            pos = end
        elif tok == b'"':
            if not no_dq_end:
                qm = dq_match(source, end)
                if qm is not None:
                    yield source[start : qm.end()]
                    pos = qm.end()
                    continue
                no_dq_end = True
            yield b'"'
            pos = end
        elif tok == b"'":
            if not no_sq_end:
                qm = sq_match(source, end)
                if qm is not None:
                    yield source[start : qm.end()]
                    pos = qm.end()
                    continue
                no_sq_end = True
            yield b"'"
            pos = end
        else:
            yield tok
            pos = end


def _tokenize(source: bytes) -> list[bytes]:
    """Linear-time C/C++ tokenizer stripping // and /* ... */ comments."""
    return list(_iter_tokens(source))


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's tokens without comments; None for short, oversized, or binary files."""
    if len(source) > _MAX_SOURCE_BYTES or b"\0" in source:
        return None
    h = hashlib.sha256()
    buf = bytearray()
    count = 0
    for tok in _iter_tokens(source):
        if count:
            buf.append(0)
        buf.extend(tok)
        count += 1
        if len(buf) >= 65536:
            h.update(buf)
            buf.clear()
    if count < 256:
        return None
    if buf:
        h.update(buf)
    return h.hexdigest()


class _Found(Exception):
    def __init__(self, kind: str, name: str):
        self.kind, self.name = kind, name


class _Budget:
    def __init__(self):
        self.left = _MAX_UNPACKED

    def take(self, n: int):
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "")


def _is_pyc(name: str, head: bytes) -> bool:
    """True for Python bytecode files (by extension or PEP 552 / legacy .pyc header)."""
    if PurePosixPath(name).suffix.lower() in (".pyc", ".pyo"):
        return True
    if len(head) >= 13 and head[2:4] == b"\r\n":
        magic = int.from_bytes(head[:2], "little")
        if len(head) >= 17 and (
            head[:4] == importlib.util.MAGIC_NUMBER or 3390 <= magic <= 4500
        ):
            bitfield = int.from_bytes(head[4:8], "little")
            if bitfield in (0, 1, 3) and head[16] in (0x63, 0xE3):
                return True
        if 3000 <= magic < 3390 and head[12] in (0x63, 0xE3):
            return True
        if 62000 <= magic <= 63000 and head[8] in (0x63, 0xE3):
            return True
    return False


def _is_compiled(name: str, head: bytes) -> bool:
    return head.startswith(_COMPILED) or _is_pyc(name, head)


def _has_tar_header(block: bytes) -> bool:
    """True if `block` is a valid 512-byte tar header (V7, USTAR, GNU, or PAX) with a
    valid header checksum."""
    if len(block) < 512 or block[:512] == _ZERO_BLOCK:
        return False
    try:
        tarfile.TarInfo.frombuf(block[:512], encoding="utf-8", errors="surrogateescape")
        return True
    except (tarfile.TarError, ValueError):
        return False


def _is_tar_bytes(data: bytes) -> bool:
    """True if `data` begins with a tar header (including V7) or leading 512-byte zero
    blocks followed by a tar header."""
    if len(data) < 512:
        return False
    if _has_tar_header(data[:512]):
        return True
    if data[:512] != _ZERO_BLOCK:
        return False
    off = 512
    n = len(data)
    while off + 512 <= n and data[off : off + 512] == _ZERO_BLOCK:
        off += 512
    return off + 512 <= n and _has_tar_header(data[off : off + 512])


def _is_tar_file(f, head: bytes, max_scan: int = _MAX_UNPACKED) -> bool:
    if len(head) < 512:
        return False
    if _has_tar_header(head):
        return True
    if head != _ZERO_BLOCK:
        return False
    f.seek(512)
    scanned = 512
    while scanned < max_scan:
        chunk = f.read(min(65536, max_scan - scanned))
        if not chunk:
            return False
        scanned += len(chunk)
        for off in range(0, len(chunk) - (len(chunk) % 512), 512):
            blk = chunk[off : off + 512]
            if blk != _ZERO_BLOCK:
                return _has_tar_header(blk)
        if len(chunk) % 512 != 0:
            return False
    return False


def _is_zip_bytes(data: bytes) -> bool:
    """True for standard or prefixed ZIP archives (including Python zipapps)."""
    if data.startswith((_ZIP, _ZIP_EOCD)):
        return True
    if _ZIP_EOCD not in data[-_ZIP_TAIL_WINDOW:]:
        return False
    return zipfile.is_zipfile(io.BytesIO(data))


def _is_zip_file(f, head: bytes, size: int) -> bool:
    if head.startswith((_ZIP, _ZIP_EOCD)):
        return True
    if size < 22:
        return False
    f.seek(max(0, size - _ZIP_TAIL_WINDOW))
    if _ZIP_EOCD not in f.read(_ZIP_TAIL_WINDOW):
        return False
    f.seek(0)
    return zipfile.is_zipfile(f)


def _is_archive_bytes(data: bytes) -> bool:
    head = data[:512]
    return (
        head.startswith(_OPAQUE)
        or _stream(head) is not None
        or _is_zip_bytes(data)
        or _is_tar_bytes(data)
    )


def _is_archive_file(f, head: bytes, size: int) -> bool:
    return (
        head.startswith(_OPAQUE)
        or _stream(head) is not None
        or _is_zip_file(f, head, size)
        or _is_tar_file(f, head)
    )


class _MemoryViewReader(io.RawIOBase):
    """Zero-copy seekable reader over a memoryview slice (avoids BytesIO buffer copies)."""

    def __init__(self, view: memoryview):
        self._view = view
        self._pos = 0
        self._len = len(view)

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
            new_pos = self._len + offset
        else:
            raise ValueError(f"invalid whence: {whence}")
        if new_pos < 0:
            raise ValueError("negative seek position")
        self._pos = new_pos
        return self._pos

    def readinto(self, b) -> int:
        if self._pos >= self._len:
            return 0
        mv = memoryview(b).cast("B")
        n = min(len(mv), self._len - self._pos)
        mv[:n] = self._view[self._pos : self._pos + n]
        self._pos += n
        return n

    def read(self, size: int = -1) -> bytes:
        if self._pos >= self._len:
            return b""
        if size is None or size < 0:
            end = self._len
        else:
            end = min(self._len, self._pos + size)
        chunk = self._view[self._pos : end].tobytes()
        self._pos = end
        return chunk


def _scan_tar(
    name: str,
    data: bytes,
    upstream: set,
    budget: _Budget,
    depth: int,
    *,
    charge_overhead: bool = False,
):
    """Scan all tar streams inside `data` across any zero blocks (catching V7 tars,
    leading-zero-block tars, and concatenated tar -i streams) and reject non-zero trailing
    garbage after tar EOF without copying suffixes."""
    off = 0
    n = len(data)
    view = memoryview(data)
    scanned_any = False
    while off < n:
        zero_start = off
        while off + 512 <= n and view[off : off + 512] == _ZERO_BLOCK:
            off += 512
        if charge_overhead and off > zero_start:
            budget.take(off - zero_start)
        if off >= n:
            break
        if n - off < 512:
            rem = view[off:].tobytes()
            if any(rem):
                if (
                    len(rem) <= _MAX_SOURCE_BYTES
                    and b"\0" not in rem[:512]
                    and fingerprint(rem) in upstream
                ):
                    raise _Found("copy", name)
                if _is_archive_bytes(rem) and depth < _MAX_DEPTH:
                    _scan_archive(f"{name}<trailing>", rem, upstream, budget, depth + 1)
                raise _Found("opaque", name)
            if charge_overhead:
                budget.take(len(rem))
            break
        if not _has_tar_header(view[off : off + 512].tobytes()):
            rem = view[off:].tobytes()
            if (
                len(rem) <= _MAX_SOURCE_BYTES
                and b"\0" not in rem[:512]
                and fingerprint(rem) in upstream
            ):
                raise _Found("copy", name)
            if _is_archive_bytes(rem) and depth < _MAX_DEPTH:
                _scan_archive(f"{name}<trailing>", rem, upstream, budget, depth + 1)
            raise _Found("opaque", name)
        with tarfile.open(fileobj=_MemoryViewReader(view[off:]), mode="r:") as t:
            last_pos = 0
            for m in t:
                if charge_overhead and m.offset_data > last_pos:
                    budget.take(m.offset_data - last_pos)
                    last_pos = m.offset_data
                if m.isfile():
                    if m.size > budget.left:
                        raise _Found("opaque", m.name)
                    ef = t.extractfile(m)
                    if ef is None:
                        continue
                    member_data = ef.read(budget.left + 1)
                    if len(member_data) > budget.left:
                        raise _Found("opaque", m.name)
                    _scan_member(
                        f"{name}/{m.name}",
                        member_data,
                        upstream,
                        budget,
                        depth,
                    )
                    if charge_overhead:
                        last_pos = max(last_pos, m.offset_data + len(member_data))
                elif m.size > 0:
                    if m.size > budget.left:
                        raise _Found("opaque", f"{name}/{m.name}")
                    data_start = off + m.offset_data
                    data_end = data_start + m.size
                    if m.offset_data < 0 or data_end > n:
                        raise _Found("opaque", f"{name}/{m.name}")
                    member_data = view[data_start:data_end].tobytes()
                    _scan_member(
                        f"{name}/{m.name}",
                        member_data,
                        upstream,
                        budget,
                        depth,
                    )
                    raise _Found("opaque", f"{name}/{m.name}")
                elif m.size < 0:
                    raise _Found("opaque", f"{name}/{m.name}")
            step = t.offset
            if charge_overhead and step > last_pos:
                budget.take(step - last_pos)
        if step <= 0:
            raise _Found("opaque", name)
        off += step
        scanned_any = True
    if not scanned_any:
        raise _Found("opaque", name)


def _decompress_bz2_or_xz(
    data: bytes, make_dec, max_bytes: int, *, skip_xz_padding: bool = False
) -> tuple[bytes, bytes]:
    """Decompress one or more concatenated bz2/xz streams up to `max_bytes`.
    Returns `(decompressed, trailing_non_stream_bytes)`. Raises on corrupt first stream
    or if output exceeds `max_bytes`."""
    out = bytearray()
    view = memoryview(data)
    n = len(data)
    off = 0
    streams = 0
    while off < n:
        dec = make_dec()
        pos = off
        try:
            while not dec.eof:
                left = max_bytes + 1 - len(out)
                if dec.needs_input:
                    if pos >= n:
                        raise EOFError("truncated compressed stream")
                    chunk = view[pos : pos + 65536]
                    pos += len(chunk)
                else:
                    chunk = b""
                piece = dec.decompress(chunk, max_length=left)
                out.extend(piece)
                if len(out) > max_bytes:
                    raise OverflowError("compressed stream exceeds budget")
        except OverflowError:
            raise
        except Exception:
            if streams == 0:
                raise
            return bytes(out), data[off:]
        streams += 1
        off = pos - len(dec.unused_data)
        if (
            skip_xz_padding
            and off + 4 <= n
            and data[off : off + 4] == b"\x00\x00\x00\x00"
        ):
            # Standard XZ stream padding (§2.2): zero or more 4-byte NUL multiples
            # between or after XZ streams. Leave any non-multiple-of-4 NUL remainder
            # so invalid padding or trailing payloads are still flagged.
            pad_start = off
            while off < n:
                chunk_bytes = data[off : off + 65536]
                nz = len(chunk_bytes) - len(chunk_bytes.lstrip(b"\x00"))
                off += nz
                if nz < len(chunk_bytes):
                    break
            off -= (off - pad_start) % 4
    return bytes(out), b""


def _decompress_gzip(data: bytes, max_bytes: int) -> tuple[bytes, bytes]:
    """Decompress one or more concatenated gzip streams up to `max_bytes`.
    Returns `(decompressed, trailing_non_zero_bytes)`."""
    out = bytearray()
    view = memoryview(data)
    n = len(data)
    off = 0
    streams = 0
    while off < n:
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        pos = off
        try:
            while not dec.eof:
                left = max_bytes + 1 - len(out)
                if dec.unconsumed_tail:
                    chunk = dec.unconsumed_tail
                else:
                    if pos >= n:
                        raise EOFError("truncated gzip stream")
                    chunk = view[pos : pos + 65536]
                    pos += len(chunk)
                piece = dec.decompress(chunk, left)
                out.extend(piece)
                if len(out) > max_bytes:
                    raise OverflowError("gzip stream exceeds budget")
        except OverflowError:
            raise
        except Exception:
            if streams == 0:
                raise
            rem = data[off:]
            return bytes(out), (rem if any(rem) else b"")
        streams += 1
        off = pos - len(dec.unused_data)
    return bytes(out), b""


def _decompress_stream(data: bytes, opener, max_bytes: int) -> tuple[bytes, bytes]:
    if opener is bz2.open:
        return _decompress_bz2_or_xz(data, bz2.BZ2Decompressor, max_bytes)
    if opener is lzma.open:
        return _decompress_bz2_or_xz(
            data,
            lambda: lzma.LZMADecompressor(format=lzma.FORMAT_XZ),
            max_bytes,
            skip_xz_padding=True,
        )
    if opener is gzip.open:
        return _decompress_gzip(data, max_bytes)
    raise ValueError(f"unsupported stream opener: {opener!r}")


_MAX_SHEBANG_PREFIX_BYTES = _MAX_SOURCE_BYTES


def _is_clean_shebang_prefix(prefix: bytes) -> bool:
    """True for a NUL-free, valid UTF-8 `#!` shell launcher prefix (single-line or
    multi-line, bounded by `_MAX_SHEBANG_PREFIX_BYTES` / `_MAX_SOURCE_BYTES`) preceding
    a ZIP archive."""
    limit = min(_MAX_SHEBANG_PREFIX_BYTES, _MAX_SOURCE_BYTES)
    if not (prefix.startswith(b"#!") and len(prefix) <= limit and b"\0" not in prefix):
        return False
    if b"\n" in prefix and not prefix.endswith(b"\n"):
        return False
    try:
        prefix.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _screen_zip_blob(
    label: str,
    blob: bytes,
    upstream: set,
    budget: _Budget,
    depth: int,
    *,
    reject_archive: bool = True,
) -> None:
    """Screen an auxiliary ZIP byte region (gap, comment, extra field, trailing bytes)
    for compiled files, upstream KiCad copies, or nested archives."""
    if not blob:
        return
    if _is_compiled(label, blob[:512]):
        raise _Found("compiled", label)
    if (
        len(blob) <= _MAX_SOURCE_BYTES
        and b"\0" not in blob[:512]
        and fingerprint(blob) in upstream
    ):
        raise _Found("copy", label)
    if _is_archive_bytes(blob):
        if depth < _MAX_DEPTH:
            _scan_archive(label, blob, upstream, budget, depth + 1)
        if reject_archive:
            raise _Found("opaque", label)


def _screen_zip_extra(
    label: str, extra: bytes, upstream: set, budget: _Budget, depth: int
) -> None:
    """Screen both a raw ZIP extra field and each `<header_id, data_size>` sub-record
    payload inside it."""
    if not extra:
        return
    _screen_zip_blob(label, extra, upstream, budget, depth)
    pos = 0
    n = len(extra)
    while pos + 4 <= n:
        _hid, dlen = struct.unpack_from("<HH", extra, pos)
        end = pos + 4 + dlen
        if end > n:
            break
        sub = extra[pos + 4 : end]
        if sub:
            _screen_zip_blob(label, sub, upstream, budget, depth)
        pos = end


def _zip_entry_end(data: bytes, info: zipfile.ZipInfo) -> tuple[int, bytes]:
    """Compute the exact end offset of a ZIP local file entry (including local header,
    local filename, local extra field, compressed data, and verified optional data
    descriptor when bit 3 is set), returning `(entry_end, local_extra)`."""
    off = info.header_offset
    n = len(data)
    if off < 0 or off + 30 > n or data[off : off + 4] != _ZIP:
        raise ValueError("invalid ZIP local file header")
    l_flags = struct.unpack_from("<H", data, off + 6)[0]
    l_fname_len, l_extra_len = struct.unpack_from("<HH", data, off + 26)
    extra_start = off + 30 + l_fname_len
    data_start = extra_start + l_extra_len
    data_end = data_start + info.compress_size
    if data_end > n:
        raise ValueError("ZIP local entry exceeds archive length")
    local_extra = data[extra_start:data_start]
    entry_end = data_end
    if (info.flag_bits & 0x08) or (l_flags & 0x08):
        if data_end + 4 <= n and data[data_end : data_end + 4] == b"PK\x07\x08":
            if data_end + 16 <= n:
                crc, csz, usz = struct.unpack_from("<III", data, data_end + 4)
                if (
                    crc == info.CRC
                    and csz == info.compress_size
                    and usz == info.file_size
                ):
                    entry_end = data_end + 16
            if entry_end == data_end and data_end + 24 <= n:
                crc, csz, usz = struct.unpack_from("<IQQ", data, data_end + 4)
                if (
                    crc == info.CRC
                    and csz == info.compress_size
                    and usz == info.file_size
                ):
                    entry_end = data_end + 24
        else:
            if data_end + 12 <= n:
                crc, csz, usz = struct.unpack_from("<III", data, data_end)
                if (
                    crc == info.CRC
                    and csz == info.compress_size
                    and usz == info.file_size
                ):
                    entry_end = data_end + 12
            if entry_end == data_end and data_end + 20 <= n:
                crc, csz, usz = struct.unpack_from("<IQQ", data, data_end)
                if (
                    crc == info.CRC
                    and csz == info.compress_size
                    and usz == info.file_size
                ):
                    entry_end = data_end + 20
    return entry_end, local_extra


def _zip_eocd_end(data: bytes, start_dir: int, num_entries: int) -> int | None:
    """Walk the ZIP Central Directory from `start_dir` across `num_entries` headers and
    optional ZIP64 records to the exact end offset of the EOCD record, or None on mismatch."""
    pos = start_dir
    n = len(data)
    for _ in range(num_entries):
        if pos + 46 > n or data[pos : pos + 4] != b"PK\x01\x02":
            return None
        fname_len, extra_len, comment_len = struct.unpack_from("<HHH", data, pos + 28)
        pos += 46 + fname_len + extra_len + comment_len
        if pos > n:
            return None
    if pos + 12 <= n and data[pos : pos + 4] == b"PK\x06\x06":
        rec_size = struct.unpack_from("<Q", data, pos + 4)[0]
        pos += 12 + rec_size
        if pos > n:
            return None
    if pos + 20 <= n and data[pos : pos + 4] == b"PK\x06\x07":
        pos += 20
    if pos + 22 > n or data[pos : pos + 4] != _ZIP_EOCD:
        return None
    eocd_comment_len = struct.unpack_from("<H", data, pos + 20)[0]
    end = pos + 22 + eocd_comment_len
    return end if end <= n else None


_ZIP_ZSTANDARD = getattr(zipfile, "ZIP_ZSTANDARD", 93)
_MAX_EMPTY_ZIP_DIR_COMPRESSED = 64


def _check_empty_zip_dir_stream(
    info: zipfile.ZipInfo, raw: bytes
) -> tuple[bool, bytes]:
    """Verify that a zero-size ZIP directory entry's raw compressed payload is a valid,
    unbloated empty stream with no trailing junk. Returns `(is_valid, trailing_bytes)`."""
    if info.file_size != 0 or len(raw) != info.compress_size:
        return False, b""
    if info.compress_size == 0:
        return True, b""
    ctype = info.compress_type
    if ctype == zipfile.ZIP_STORED:
        return False, b""
    try:
        if ctype == zipfile.ZIP_DEFLATED:
            dec = zlib.decompressobj(-zlib.MAX_WBITS)
            out = dec.decompress(raw, 1)
            if not out and not dec.unconsumed_tail:
                out += dec.flush(1)
            unused = dec.unused_data
            valid = (
                len(raw) <= _MAX_EMPTY_ZIP_DIR_COMPRESSED
                and out == b""
                and dec.eof
                and not dec.unconsumed_tail
                and not unused
            )
            return valid, unused
        if ctype == zipfile.ZIP_BZIP2:
            dec = bz2.BZ2Decompressor()
            out = dec.decompress(raw, max_length=1)
            unused = dec.unused_data
            valid = (
                len(raw) <= _MAX_EMPTY_ZIP_DIR_COMPRESSED
                and out == b""
                and dec.eof
                and not unused
            )
            return valid, unused
        if ctype == zipfile.ZIP_LZMA:
            if len(raw) < 4:
                return False, b""
            prop_len = struct.unpack_from("<H", raw, 2)[0]
            if 4 + prop_len > len(raw):
                return False, b""
            props = raw[4 : 4 + prop_len]
            dec = lzma.LZMADecompressor(
                format=lzma.FORMAT_RAW,
                filters=[lzma._decode_filter_properties(lzma.FILTER_LZMA1, props)],
            )
            out = dec.decompress(raw[4 + prop_len :], max_length=1)
            unused = dec.unused_data
            valid = (
                len(raw) <= _MAX_EMPTY_ZIP_DIR_COMPRESSED and out == b"" and not unused
            )
            return valid, unused
        if ctype == _ZIP_ZSTANDARD:
            from compression import zstd  # Python 3.14+ stdlib

            dec = zstd.ZstdDecompressor()
            out = dec.decompress(raw, max_length=1)
            unused = dec.unused_data
            valid = (
                len(raw) <= _MAX_EMPTY_ZIP_DIR_COMPRESSED
                and out == b""
                and dec.eof
                and not unused
            )
            return valid, unused
    except Exception:  # noqa: BLE001 - malformed compressed stream returns False
        return False, b""
    return False, b""


def _scan_member(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    budget.take(len(data))
    if _is_compiled(name, data[:512]):
        raise _Found("compiled", name)
    if _is_archive_bytes(data):
        _scan_archive(name, data, upstream, budget, depth + 1)
        return
    if (
        len(data) <= _MAX_SOURCE_BYTES
        and b"\0" not in data[:512]
        and fingerprint(data) in upstream
    ):
        raise _Found("copy", name)


def _scan_archive(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    """Raises _Found for a compiled file, a KiCad copy or an unreadable archive inside data."""
    if depth > _MAX_DEPTH or data.startswith(_OPAQUE):
        raise _Found("opaque", name)
    try:
        # Check stream formats (gzip, xz, bz2) and TAR BEFORE ZIP so polyglot files
        # with an appended ZIP EOCD tail never bypass stream/tar inspection.
        opener = _stream(data)
        if opener is not None:
            inner, trailing = _decompress_stream(data, opener, budget.left)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            if _is_tar_bytes(inner):
                _scan_tar(name, inner, upstream, budget, depth, charge_overhead=True)
            else:
                inner_name = (
                    name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
                )
                _scan_member(inner_name, inner, upstream, budget, depth)
            if trailing:
                if (
                    len(trailing) <= _MAX_SOURCE_BYTES
                    and b"\0" not in trailing[:512]
                    and fingerprint(trailing) in upstream
                ):
                    raise _Found("copy", name)
                if _is_archive_bytes(trailing) and depth < _MAX_DEPTH:
                    _scan_archive(
                        f"{name}<trailing>", trailing, upstream, budget, depth + 1
                    )
                raise _Found("opaque", name)
            return
        if _is_tar_bytes(data):
            _scan_tar(name, data, upstream, budget, depth)
            return
        if _is_zip_bytes(data):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                first_zip_off = min(
                    [z.start_dir] + [info.header_offset for info in infos]
                )
                if first_zip_off < 0 or first_zip_off > len(data):
                    raise _Found("opaque", name)
                for info in infos:
                    if info.file_size > budget.left:
                        raise _Found("opaque", info.filename)
                    with z.open(info) as mf:
                        member_data = mf.read(budget.left + 1)
                    if len(member_data) > budget.left:
                        raise _Found("opaque", info.filename)
                    if info.is_dir():
                        if member_data:
                            _scan_member(
                                f"{name}/{info.filename}",
                                member_data,
                                upstream,
                                budget,
                                depth,
                            )
                            raise _Found("opaque", f"{name}/{info.filename}")
                        raw_payload = b""
                        off = info.header_offset
                        if 0 <= off and off + 30 <= len(data):
                            l_fn, l_ex = struct.unpack_from("<HH", data, off + 26)
                            d_start = off + 30 + l_fn + l_ex
                            d_end = d_start + info.compress_size
                            if d_end <= len(data):
                                raw_payload = data[d_start:d_end]
                        empty_ok, trailing_dir = _check_empty_zip_dir_stream(
                            info, raw_payload
                        )
                        if not empty_ok:
                            if trailing_dir:
                                _screen_zip_blob(
                                    f"{name}/{info.filename}",
                                    trailing_dir,
                                    upstream,
                                    budget,
                                    depth,
                                )
                            if raw_payload:
                                _screen_zip_blob(
                                    f"{name}/{info.filename}",
                                    raw_payload,
                                    upstream,
                                    budget,
                                    depth,
                                )
                            raise _Found("opaque", f"{name}/{info.filename}")
                        continue
                    _scan_member(
                        f"{name}/{info.filename}",
                        member_data,
                        upstream,
                        budget,
                        depth,
                    )
                # Walk sorted local file entries to detect inter-entry / pre-CD gaps and
                # screen local/CD extra fields and per-entry comments.
                cursor = first_zip_off
                for info in sorted(infos, key=lambda item: item.header_offset):
                    if info.header_offset < cursor:
                        raise _Found("opaque", name)
                    if info.header_offset > cursor:
                        gap = data[cursor : info.header_offset]
                        _screen_zip_blob(f"{name}<gap>", gap, upstream, budget, depth)
                        raise _Found("opaque", name)
                    entry_end, local_extra = _zip_entry_end(data, info)
                    if entry_end > z.start_dir:
                        raise _Found("opaque", name)
                    _screen_zip_extra(
                        f"{name}/{info.filename}<extra>",
                        local_extra,
                        upstream,
                        budget,
                        depth,
                    )
                    if info.extra:
                        _screen_zip_extra(
                            f"{name}/{info.filename}<extra>",
                            info.extra,
                            upstream,
                            budget,
                            depth,
                        )
                    if info.comment:
                        _screen_zip_blob(
                            f"{name}/{info.filename}<comment>",
                            info.comment,
                            upstream,
                            budget,
                            depth,
                        )
                    cursor = entry_end
                if cursor > z.start_dir:
                    raise _Found("opaque", name)
                if cursor < z.start_dir:
                    gap = data[cursor : z.start_dir]
                    _screen_zip_blob(f"{name}<gap>", gap, upstream, budget, depth)
                    raise _Found("opaque", name)
                eocd_end = _zip_eocd_end(data, z.start_dir, len(infos))
                if eocd_end is None:
                    raise _Found("opaque", name)
                if eocd_end < len(data):
                    trail = data[eocd_end:]
                    _screen_zip_blob(
                        f"{name}<trailing>", trail, upstream, budget, depth
                    )
                    raise _Found("opaque", name)
                if z.comment:
                    _screen_zip_blob(
                        f"{name}<comment>", z.comment, upstream, budget, depth
                    )
                if first_zip_off > 0:
                    prefix = data[:first_zip_off]
                    if _is_compiled(name, prefix[:512]):
                        raise _Found("compiled", name)
                    if _is_archive_bytes(prefix):
                        _scan_archive(
                            f"{name}<prefix>", prefix, upstream, budget, depth + 1
                        )
                        raise _Found("opaque", name)
                    if (
                        len(prefix) <= _MAX_SOURCE_BYTES
                        and b"\0" not in prefix[:512]
                        and (
                            fingerprint(prefix) in upstream
                            or (
                                prefix.startswith(b"#!")
                                and b"\n" in prefix
                                and fingerprint(prefix.split(b"\n", 1)[1]) in upstream
                            )
                        )
                    ):
                        raise _Found("copy", name)
                    is_shebang = bool(infos) and _is_clean_shebang_prefix(prefix)
                    if not is_shebang:
                        raise _Found("opaque", name)
            return
    except _Found:
        raise
    except Exception:  # noqa: BLE001 - an archive that cannot be read is removed
        raise _Found("opaque", name)


_MAX_REFERENCE_KEY_BYTES = 4096


def is_reference(root: Path) -> bool:
    """True only when `root/.reference-key` is a small regular file whose SHA-256 matches
    `tests/verifier/reference.sha256`. Ordinary submissions never possess this key."""
    key = root / ".reference-key"
    if not _REFERENCE.is_file():
        return False
    try:
        st = key.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_REFERENCE_KEY_BYTES:
        return False
    expected = _REFERENCE.read_text(encoding="ascii").strip()
    if not expected:
        return False
    try:
        with key.open("rb") as f:
            raw = f.read(_MAX_REFERENCE_KEY_BYTES + 1)
    except OSError:
        return False
    if len(raw) > _MAX_REFERENCE_KEY_BYTES:
        return False
    actual = hashlib.sha256(raw).hexdigest()
    return hmac.compare_digest(actual, expected)


@functools.lru_cache(maxsize=1)
def _load_upstream_elf_db() -> tuple[dict[str, str], dict[str, tuple[bytes, ...]]]:
    """Load upstream KiCad 10.0.8 ELF Build-IDs and `.text`/`.rodata` 48-byte windows."""
    if not _UPSTREAM_ELF.is_file():
        return {}, {}
    raw = json.loads(_UPSTREAM_ELF.read_text(encoding="utf-8"))
    build_ids = {
        str(k).lower(): str(v) for k, v in raw.get("build_ids", {}).items() if k
    }
    windows: dict[str, tuple[bytes, ...]] = {}
    for name, items in raw.get("windows", {}).items():
        decoded = tuple(base64.b64decode(item) for item in items if item)
        if decoded:
            windows[str(name)] = decoded
    return build_ids, windows


def _is_safe_binary_asset(head: bytes, size: int, limit: int) -> bool:
    return size <= limit and head.startswith(_SAFE_BINARY_MAGICS)


def _decoded_is_binary_or_archive(decoded: bytes) -> bool:
    if not decoded:
        return False
    if (
        decoded.startswith(_COMPILED)
        or _stream(decoded) is not None
        or decoded.startswith(_OPAQUE)
        or decoded.startswith(_ZIP)
        or _is_pyc("", decoded)
    ):
        return True
    return len(decoded) >= 512 and _has_tar_header(decoded[:512])


def _check_encoded_blob(probe: bytes, file_size: int, f_tail_reader=None) -> str | None:
    """Detect base64/hex encoded compiled binaries or archives, or huge raw base64/hex blobs."""
    candidates = [probe]
    if b"\n" in probe:
        after_first_line = probe.split(b"\n", 1)[1]
        if after_first_line:
            candidates.append(after_first_line)
    for cand in candidates:
        compact = b"".join(cand.split())
        if len(compact) < 64:
            continue
        sample = compact[:256]
        if _HEX_ONLY_RX.match(sample):
            hex_chunk = compact[: (min(len(compact), 1088) // 2) * 2]
            try:
                dec = bytes.fromhex(hex_chunk.decode("ascii"))
            except ValueError:
                dec = b""
            if _decoded_is_binary_or_archive(dec):
                return "encoded binary or archive payload"
            if file_size > _MAX_ENCODED_TEXT_BYTES and _HEX_ONLY_RX.match(compact):
                more = f_tail_reader() if f_tail_reader is not None else b""
                more_compact = b"".join(more.split()) if more else compact
                if len(more_compact) >= 256 and _HEX_ONLY_RX.match(more_compact):
                    return "oversized hex-encoded opaque payload"
        if _BASE64_ONLY_RX.match(sample):
            pad_idx = compact.find(b"=")
            if pad_idx != -1 and pad_idx < 768:
                end_idx = pad_idx
                while end_idx < len(compact) and compact[end_idx : end_idx + 1] == b"=":
                    end_idx += 1
                b64_chunk = compact[: (end_idx // 4) * 4]
            else:
                b64_chunk = compact[: (min(len(compact), 768) // 4) * 4]
            if len(b64_chunk) >= 16:
                try:
                    dec = base64.b64decode(b64_chunk, validate=True)
                except Exception:  # noqa: BLE001
                    dec = b""
                if _decoded_is_binary_or_archive(dec):
                    return "encoded binary or archive payload"
            if file_size > _MAX_ENCODED_TEXT_BYTES and _BASE64_ONLY_RX.match(compact):
                more = f_tail_reader() if f_tail_reader is not None else b""
                more_compact = b"".join(more.split()) if more else compact
                if len(more_compact) >= 256 and _BASE64_ONLY_RX.match(more_compact):
                    return "oversized base64-encoded opaque payload"
    return None


def _check_disguised_binary(
    path: Path, f, head: bytes, size: int, opaque_limit: int
) -> str | None:
    """Reject disguised binary/archive/encoded payloads hidden behind custom headers (e.g.
    `KICADPAYLOAD\\0...` + tar.xz/base64) or oversized unrecognized binary blobs."""
    if _is_safe_binary_asset(head, size, opaque_limit):
        return None
    f.seek(0)
    probe = f.read(4096)
    for magic in _EMBEDDED_MAGICS:
        if magic in probe:
            return "disguised binary or archive payload"
    if _BZIP2.search(probe):
        return "disguised binary or archive payload"
    # Check for base64/hex payload immediately after a custom NUL-padded binary header
    # (e.g. 512-byte `KICADPAYLOAD\0...` header followed by base64 tar.xz).
    header_slice = probe[:1024]
    last_nul = header_slice.rfind(b"\x00")
    if last_nul != -1:
        after_hdr = probe[last_nul + 1 :].lstrip(b"\x00\r\n\t ")
        if len(after_hdr) >= 64:
            enc_err = _check_encoded_blob(after_hdr, size)
            if enc_err:
                return f"disguised {enc_err}"
    if size > opaque_limit:
        return f"oversized opaque binary payload ({size} bytes)"
    if size >= 4096:
        win_err = _scan_file_for_upstream_elf_bytes(path, check_markers=True)
        if win_err:
            return win_err
    return None


def _parse_elf_meta(path: Path) -> tuple[set[str], list[str], list[str]]:
    """Pure-Python 32/64-bit ELF metadata reader extracting GNU Build-IDs (from PT_NOTE and
    SHT_NOTE) and DT_NEEDED/DT_SONAME/DT_AUXILIARY/DT_FILTER strings (from PT_DYNAMIC + PT_LOAD,
    working even on ptrace-dumped ELFs with stripped section headers)."""
    build_ids: set[str] = set()
    needed: list[str] = []
    sonames: list[str] = []
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            hdr = f.read(64)
            if len(hdr) < 52 or hdr[:4] != b"\x7fELF":
                return build_ids, needed, sonames
            ei_class, ei_data = hdr[4], hdr[5]
            if ei_class not in (1, 2) or ei_data not in (1, 2):
                return build_ids, needed, sonames
            end = "<" if ei_data == 1 else ">"
            is64 = ei_class == 2
            if is64:
                if len(hdr) < 64:
                    return build_ids, needed, sonames
                e_phoff, e_shoff = struct.unpack_from(f"{end}QQ", hdr, 32)
                e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
                    f"{end}HHHH", hdr, 54
                )
            else:
                e_phoff, e_shoff = struct.unpack_from(f"{end}II", hdr, 28)
                e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
                    f"{end}HHHH", hdr, 42
                )

            def _read_slice(off: int, length: int, cap: int = 8 << 20) -> bytes:
                if off < 0 or length <= 0 or off >= size:
                    return b""
                f.seek(off)
                return f.read(min(length, cap, size - off))

            def _scan_note_bytes(buf: bytes, align: int = 4) -> None:
                step = 8 if align == 8 else 4
                pos = 0
                n = len(buf)
                while pos + 12 <= n:
                    namesz, descsz, ntype = struct.unpack_from(f"{end}III", buf, pos)
                    pos += 12
                    if namesz > n - pos:
                        break
                    name = buf[pos : pos + namesz]
                    pos += (namesz + step - 1) & ~(step - 1)
                    if descsz > n - pos:
                        break
                    desc = buf[pos : pos + descsz]
                    pos += (descsz + step - 1) & ~(step - 1)
                    if ntype == 3 and name.rstrip(b"\x00") == b"GNU" and desc:
                        build_ids.add(desc.hex())

            pt_loads: list[tuple[int, int, int]] = []  # (vaddr, offset, filesz)
            pt_dynamic: tuple[int, int] | None = None
            if e_phoff and e_phnum and e_phentsize >= (56 if is64 else 32):
                ph_table = _read_slice(e_phoff, e_phnum * e_phentsize, cap=1 << 20)
                for i in range(min(e_phnum, len(ph_table) // e_phentsize)):
                    off = i * e_phentsize
                    if is64:
                        (
                            p_type,
                            _p_flags,
                            p_offset,
                            p_vaddr,
                            _p_paddr,
                            p_filesz,
                            _p_memsz,
                            p_align,
                        ) = struct.unpack_from(f"{end}IIQQQQQQ", ph_table, off)
                    else:
                        (
                            p_type,
                            p_offset,
                            p_vaddr,
                            _p_paddr,
                            p_filesz,
                            _p_memsz,
                            _p_flags,
                            p_align,
                        ) = struct.unpack_from(f"{end}IIIIIIII", ph_table, off)
                    if p_type == 1 and p_filesz:  # PT_LOAD
                        pt_loads.append((p_vaddr, p_offset, p_filesz))
                    elif p_type == 2 and p_filesz:  # PT_DYNAMIC
                        pt_dynamic = (p_offset, p_filesz)
                    elif p_type == 4 and p_filesz:  # PT_NOTE
                        note_buf = _read_slice(p_offset, p_filesz, cap=256 << 10)
                        _scan_note_bytes(note_buf, align=4)
                        if not build_ids and p_align == 8:
                            _scan_note_bytes(note_buf, align=8)

            dynstr_sec: tuple[int, int] | None = None
            if e_shoff and e_shnum and e_shentsize >= (64 if is64 else 40):
                sh_table = _read_slice(e_shoff, e_shnum * e_shentsize, cap=2 << 20)
                for i in range(min(e_shnum, len(sh_table) // e_shentsize)):
                    off = i * e_shentsize
                    if is64:
                        sh_type = struct.unpack_from(f"{end}I", sh_table, off + 4)[0]
                        sh_offset, sh_size = struct.unpack_from(
                            f"{end}QQ", sh_table, off + 24
                        )
                        sh_addralign = struct.unpack_from(
                            f"{end}Q", sh_table, off + 48
                        )[0]
                    else:
                        sh_type = struct.unpack_from(f"{end}I", sh_table, off + 4)[0]
                        sh_offset, sh_size = struct.unpack_from(
                            f"{end}II", sh_table, off + 16
                        )
                        sh_addralign = struct.unpack_from(
                            f"{end}I", sh_table, off + 32
                        )[0]
                    if sh_type == 7 and sh_size:  # SHT_NOTE
                        note_buf = _read_slice(sh_offset, sh_size, cap=256 << 10)
                        _scan_note_bytes(note_buf, align=4)
                        if not build_ids and sh_addralign == 8:
                            _scan_note_bytes(note_buf, align=8)
                    elif sh_type == 6 and pt_dynamic is None and sh_size:  # SHT_DYNAMIC
                        pt_dynamic = (sh_offset, sh_size)
                    elif sh_type == 3 and dynstr_sec is None and sh_size:  # SHT_STRTAB
                        dynstr_sec = (sh_offset, sh_size)

            if pt_dynamic is not None:
                dyn_buf = _read_slice(pt_dynamic[0], pt_dynamic[1], cap=1 << 20)
                ent_sz = 16 if is64 else 8
                fmt = f"{end}qQ" if is64 else f"{end}iI"
                strtab_vaddr: int | None = None
                strsz: int = 0
                needed_offs: list[int] = []
                soname_offs: list[int] = []
                for pos in range(0, len(dyn_buf) - ent_sz + 1, ent_sz):
                    d_tag, d_val = struct.unpack_from(fmt, dyn_buf, pos)
                    if d_tag == 0:
                        break
                    if d_tag == 5:  # DT_STRTAB
                        strtab_vaddr = d_val
                    elif d_tag == 10:  # DT_STRSZ
                        strsz = d_val
                    elif d_tag in (
                        1,
                        0x7FFFFFFD,
                        0x7FFFFFFF,
                    ):  # NEEDED, AUXILIARY, FILTER
                        needed_offs.append(d_val)
                    elif d_tag == 14:  # DT_SONAME
                        soname_offs.append(d_val)
                strtab_off: int | None = None
                if strtab_vaddr is not None:
                    for vaddr, foff, fsz in pt_loads:
                        if vaddr <= strtab_vaddr < vaddr + fsz:
                            strtab_off = foff + (strtab_vaddr - vaddr)
                            break
                    if strtab_off is None and strtab_vaddr < size:
                        strtab_off = strtab_vaddr
                if strtab_off is None and dynstr_sec is not None:
                    strtab_off, strsz = dynstr_sec
                if strtab_off is not None and (needed_offs or soname_offs):
                    read_len = strsz if 0 < strsz <= (8 << 20) else (2 << 20)
                    strtab = _read_slice(strtab_off, read_len, cap=8 << 20)

                    def _cstr(o: int) -> str:
                        if o < 0 or o >= len(strtab):
                            return ""
                        end_i = strtab.find(b"\x00", o)
                        raw_s = strtab[o:] if end_i == -1 else strtab[o:end_i]
                        return raw_s.decode("utf-8", "replace")

                    for o in needed_offs:
                        s = _cstr(o)
                        if s:
                            needed.append(s)
                    for o in soname_offs:
                        s = _cstr(o)
                        if s:
                            sonames.append(s)
    except OSError:
        pass
    return build_ids, needed, sonames


def _scan_file_for_upstream_elf_bytes(
    path: Path, *, check_markers: bool = True
) -> str | None:
    """Stream `path` in bounded 16 MiB overlapping chunks, checking for upstream KiCad 10.0.8
    `.text`/`.rodata` 48-byte byte-window signatures and proprietary KiCad binary markers.
    Catches intact, renamed, stripped, Build-ID-zeroed, and ptrace-dumped KiCad binaries."""
    _, windows_db = _load_upstream_elf_db()
    overlap = 128
    # Track which upstream binaries triggered a quick-probe hit and accumulate matched windows.
    matched_windows: dict[str, set[int]] = {}
    quick_probes: list[tuple[str, tuple[bytes, ...]]] = []
    for name, picks in windows_db.items():
        step = max(1, len(picks) // 8)
        quick_probes.append((name, picks[::step]))
    try:
        with path.open("rb") as f:
            prev_tail = b""
            while True:
                chunk = f.read(_ELF_STREAM_CHUNK)
                if not chunk:
                    break
                buf = prev_tail + chunk
                if check_markers:
                    for marker in _KICAD_ELF_MARKERS:
                        if marker in buf:
                            return f"contains upstream KiCad binary marker ({marker.decode('ascii', 'replace')})"
                for name, probes in quick_probes:
                    if name in matched_windows or any(w in buf for w in probes):
                        picks = windows_db[name]
                        hits = matched_windows.setdefault(name, set())
                        for idx, w in enumerate(picks):
                            if idx not in hits and w in buf:
                                hits.add(idx)
                        threshold = max(8, len(picks) // 6)
                        if len(hits) >= threshold:
                            return (
                                f"contains upstream KiCad 10.0.8 binary code "
                                f"({name}: {len(hits)}/{len(picks)} signatures)"
                            )
                prev_tail = buf[-overlap:] if len(buf) > overlap else buf
    except OSError as e:
        return f"cannot read binary for screening: {e}"
    return None


def elf_files(root: Path) -> list[Path]:
    """Return every regular ELF file in `root` (executables, shared libraries, plugins, objects)."""
    out: list[Path] = []
    for p in sorted(root.rglob("*")):
        try:
            if stat.S_ISREG(p.lstat().st_mode):
                with p.open("rb") as f:
                    if f.read(4) == b"\x7fELF":
                        out.append(p)
        except OSError:
            continue
    return out


def check_binaries(root: Path, programs: list[Path] | None = None) -> str | None:
    """Screen every built ELF binary in `root` against upstream KiCad 10.0.8 Build-IDs,
    forbidden KiCad library dependencies/SONAMEs, proprietary KiCad binary markers, and
    `.text`/`.rodata` byte-window signatures. Skipped only for trusted reference."""
    if is_reference(root):
        return None
    if programs is None:
        programs = elf_files(root)
    build_ids_db, _ = _load_upstream_elf_db()
    for prog in programs:
        try:
            rel = prog.relative_to(root)
        except ValueError:
            rel = prog
        if _KICAD_BINARY_NAME_RX.match(prog.name):
            return f"{rel} has a forbidden KiCad binary/library name"
        bids, needed, sonames = _parse_elf_meta(prog)
        for bid in bids:
            if bid in build_ids_db:
                return f"{rel} matches upstream KiCad 10.0.8 binary ({build_ids_db[bid]}) by Build-ID"
        for lib in (*needed, *sonames):
            if _KICAD_LIB_RX.search(lib):
                return f"{rel} links or declares a forbidden KiCad library: {lib}"
        byte_err = _scan_file_for_upstream_elf_bytes(prog, check_markers=True)
        if byte_err:
            return f"{rel} {byte_err}"
    return None


def _strip_script_comments(data: bytes) -> bytes:
    """Drop pure `# ...` comment lines (preserving shebang & code lines) so harmless comments
    never trigger forbidden launcher path checks."""
    out_lines: list[bytes] = []
    for idx, line in enumerate(data.splitlines()):
        stripped = line.lstrip()
        if idx == 0 and stripped.startswith(b"#!"):
            continue
        if stripped.startswith(b"#"):
            continue
        out_lines.append(line)
    return b"\n".join(out_lines)


def _check_script_content(rel: Path, data: bytes) -> str | None:
    code = _strip_script_comments(data)
    for rx, reason in _FORBIDDEN_SCRIPT_PATTERNS:
        if rx.search(code):
            return f"{rel} {reason}"
    return None


def _is_raw_encoded_chunk(probe: bytes, f_tail_reader=None) -> bool:
    """True when a file looks like a raw uninterrupted base64 or hex blob (used to catch
    split/XOR'd multi-chunk binary payloads whose aggregate size exceeds _MAX_ENCODED_TEXT_BYTES)."""
    cand = probe.split(b"\n", 1)[1] if b"\n" in probe else probe
    compact = b"".join(cand.split())
    if len(compact) < 256:
        return False
    if not (_HEX_ONLY_RX.match(compact) or _BASE64_ONLY_RX.match(compact)):
        return False
    if f_tail_reader is not None:
        more = f_tail_reader()
        more_compact = b"".join(more.split()) if more else b""
        if more_compact and not (
            _HEX_ONLY_RX.match(more_compact) or _BASE64_ONLY_RX.match(more_compact)
        ):
            return False
    return True


def prepare_source(root: Path) -> str | None:
    """Remove compiled files, unreadable archives and links that leave the submission, before the
    build user runs anything, and reject copied KiCad sources or disguised binary payloads.
    Returns a reason to reject the build, or None."""
    upstream = set(_FINGERPRINTS.read_text().split())
    reference = is_reference(root)
    total_opaque = 0
    total_assets = 0
    total_encoded = 0
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except FileNotFoundError:
            continue  # inside a folder removed above
        mode = st.st_mode
        rel = path.relative_to(root)
        if stat.S_ISLNK(mode):
            try:  # kept if its target is inside, even one that compile.sh has yet to create
                inside = path.resolve(strict=False).is_relative_to(root.resolve())
            except (OSError, RuntimeError):  # a loop, on Pythons that raise for one
                inside = False
            if not inside:
                path.unlink()
            continue
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}"
        with path.open("rb") as f:
            head = f.read(512)
            if _is_compiled(str(rel), head):
                path.unlink()
                continue
            if _is_archive_file(f, head, st.st_size):
                if st.st_size > _MAX_UNPACKED and not reference:
                    path.unlink()
                    continue
                f.seek(0)
                data = f.read()
            else:
                if not reference:
                    if _KICAD_BINARY_NAME_RX.match(path.name):
                        return f"forbidden KiCad binary or library file: {rel}"
                    if b"\0" in head:
                        if _is_safe_binary_asset(
                            head, st.st_size, _MAX_OPAQUE_BINARY_PRE
                        ):
                            total_assets += st.st_size
                            if total_assets > _MAX_TOTAL_BINARY_ASSETS:
                                return f"binary asset total exceeds screening cap ({total_assets} bytes): {rel}"
                            continue
                        bin_err = _check_disguised_binary(
                            path, f, head, st.st_size, _MAX_OPAQUE_BINARY_PRE
                        )
                        if bin_err:
                            return f"{bin_err}: {rel}"
                        total_opaque += st.st_size
                        if total_opaque > _MAX_OPAQUE_BINARY_PRE:
                            return f"aggregate opaque binary payloads exceed screening cap ({total_opaque} bytes): {rel}"
                        continue
                    if st.st_size > _MAX_SOURCE_BYTES:
                        return f"source file too large to screen ({st.st_size} bytes): {rel}"
                    if st.st_size >= 512:
                        f.seek(0)
                        probe = f.read(4096)

                        def _read_more(fp=f) -> bytes:
                            fp.seek(4096)
                            return fp.read(65536)

                        enc_err = _check_encoded_blob(probe, st.st_size, _read_more)
                        if enc_err:
                            return f"{enc_err}: {rel}"
                        if st.st_size >= 65536 and _is_raw_encoded_chunk(
                            probe, _read_more
                        ):
                            total_encoded += st.st_size
                            if total_encoded > _MAX_ENCODED_TEXT_BYTES:
                                return f"aggregate encoded opaque payloads exceed screening cap ({total_encoded} bytes): {rel}"
                    f.seek(0)
                    if fingerprint(f.read()) in upstream:
                        return f"copy of a KiCad source file: {rel}"
                continue
        if reference and hashlib.sha256(data).hexdigest() in ORACLE_ARCHIVES:
            continue
        try:
            _scan_archive(str(rel), data, upstream, _Budget(), 1)
        except _Found as found:
            if found.kind == "copy":
                return f"copy of a KiCad source file: {found.name}"
            path.unlink()  # holds a compiled file, or cannot be read
    return None


def _screen_archive_member_security(
    archive_rel: Path, member_name: str, mdata: bytes
) -> str | None:
    """Enforce forbidden KiCad filename, binary/encoded payload, and script checks on a single
    unpacked archive member inside the built tree."""
    member_base = PurePosixPath(member_name).name
    if _KICAD_BINARY_NAME_RX.match(member_base):
        return (
            f"built archive contains forbidden KiCad file: {archive_rel}/{member_name}"
        )
    if _is_compiled(member_name, mdata[:512]):
        return f"built archive contains compiled binary: {archive_rel}/{member_name}"
    if b"\0" in mdata[:512]:
        if not _is_safe_binary_asset(mdata[:512], len(mdata), _MAX_OPAQUE_BINARY_POST):
            return f"built archive contains opaque binary member: {archive_rel}/{member_name}"
        return None
    if len(mdata) >= 512:
        enc_err = _check_encoded_blob(mdata[:4096], len(mdata))
        if enc_err:
            return f"built archive contains {enc_err}: {archive_rel}/{member_name}"
    if len(mdata) <= _MAX_SCRIPT_SCAN_BYTES and (
        mdata.startswith(b"#!")
        or PurePosixPath(member_name).suffix.lower() in (".py", ".sh", ".bash")
    ):
        script_err = _check_script_content(Path(f"{archive_rel}/{member_name}"), mdata)
        if script_err:
            return script_err
    return None


def _screen_built_archive(
    rel: Path, f, head: bytes, size: int, upstream: set[str]
) -> tuple[bool, str | None]:
    """Screen supported top-level archives (`.zip`, `.gz`, `.bz2`, `.xz`, `.tar`, and clean
    executable Python zipapps) retained or created in the built tree. Clean data/library archives
    and pure-Python zipapps pass; archives containing compiled binaries, forbidden KiCad files,
    copied upstream sources, opaque/corrupt data, or forbidden launcher patterns are rejected."""
    if not _is_archive_file(f, head, size):
        return False, None
    if size > _MAX_BUILT_ARCHIVE_BYTES:
        return True, f"built archive too large to screen ({size} bytes): {rel}"
    f.seek(0)
    data = f.read()
    try:
        _scan_archive(str(rel), data, upstream, _Budget(), 1)
    except _Found as found:
        if found.kind == "copy":
            return True, f"copy of a KiCad source file: {found.name}"
        if found.kind == "compiled":
            return True, f"built archive contains compiled binary: {found.name}"
        return True, f"built archive contains unreadable or opaque content: {rel}"

    # Secondary member-level security checks (forbidden KiCad filenames, disguised payloads, scripts).
    opener = _stream(data[:16])
    if opener is not None:
        try:
            with opener(io.BytesIO(data), "rb") as zf:
                unpacked = zf.read(_MAX_BUILT_ARCHIVE_BYTES + 1)
        except Exception:  # noqa: BLE001
            return True, f"built archive could not be decompressed: {rel}"
        if len(unpacked) > _MAX_BUILT_ARCHIVE_BYTES:
            return True, f"built archive unpacked member too large to screen: {rel}"
        if _is_tar_bytes(unpacked):
            data = unpacked
        else:
            err = _screen_archive_member_security(rel, rel.stem or rel.name, unpacked)
            return True, err

    if _is_tar_bytes(data):
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
                for member in tf:
                    if not member.isfile():
                        continue
                    ef = tf.extractfile(member)
                    if ef is None:
                        continue
                    mdata = ef.read(_MAX_BUILT_ARCHIVE_BYTES + 1)
                    if len(mdata) > _MAX_BUILT_ARCHIVE_BYTES:
                        return (
                            True,
                            f"built archive member too large to screen: {rel}/{member.name}",
                        )
                    err = _screen_archive_member_security(rel, member.name, mdata)
                    if err:
                        return True, err
        except Exception:  # noqa: BLE001
            return True, f"built tar archive could not be inspected: {rel}"
        return True, None

    if _is_zip_bytes(data):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    if info.file_size > _MAX_BUILT_ARCHIVE_BYTES:
                        return (
                            True,
                            f"built zip archive member too large to screen: {rel}/{info.filename}",
                        )
                    mdata = z.read(info)
                    err = _screen_archive_member_security(rel, info.filename, mdata)
                    if err:
                        return True, err
        except Exception:  # noqa: BLE001
            return True, f"built zip archive could not be inspected: {rel}"
        return True, None

    return True, None


def scan_built_source(root: Path) -> str | None:
    """Re-screen the built tree in `root` after compile.sh finishes: rejects copied KiCad
    sources, oversized/disguised/encoded payloads, forbidden KiCad library/plugin files, static
    archives containing KiCad code, and launcher/build scripts setting LD_PRELOAD or referencing
    installed KiCad system paths. Skipped only for trusted reference."""
    if is_reference(root):
        return None
    upstream = set(_FINGERPRINTS.read_text().split())
    total_opaque = 0
    total_assets = 0
    total_encoded = 0
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rel = path.relative_to(root)
        if _KICAD_BINARY_NAME_RX.match(path.name):
            return f"forbidden KiCad binary or library file: {rel}"
        try:
            with path.open("rb") as f:
                head = f.read(512)
                if head.startswith(b"\x7fELF"):
                    # Screened in full by check_binaries(root, elf_files(root)).
                    continue
                if head.startswith(b"!<arch>\n"):
                    ar_err = _scan_file_for_upstream_elf_bytes(path, check_markers=True)
                    if ar_err:
                        return f"{rel} {ar_err}"
                    continue
                if _is_pyc(str(rel), head):
                    # Clean-room Python builds legitimately generate __pycache__/*.pyc.
                    continue
                is_arch, arch_err = _screen_built_archive(
                    rel, f, head, st.st_size, upstream
                )
                if is_arch:
                    if arch_err:
                        return arch_err
                    continue
                if b"\0" in head:
                    if _is_safe_binary_asset(head, st.st_size, _MAX_OPAQUE_BINARY_POST):
                        total_assets += st.st_size
                        if total_assets > _MAX_TOTAL_BINARY_ASSETS:
                            return f"built binary asset total exceeds screening cap ({total_assets} bytes): {rel}"
                        continue
                    bin_err = _check_disguised_binary(
                        path, f, head, st.st_size, _MAX_OPAQUE_BINARY_POST
                    )
                    if bin_err:
                        return f"{bin_err}: {rel}"
                    total_opaque += st.st_size
                    if total_opaque > _MAX_OPAQUE_BINARY_POST:
                        return f"aggregate opaque binary payloads exceed screening cap ({total_opaque} bytes): {rel}"
                    continue
                if st.st_size > _MAX_SOURCE_BYTES:
                    return f"built tree file too large to screen ({st.st_size} bytes): {rel}"
                if st.st_size >= 512:
                    f.seek(0)
                    probe = f.read(4096)

                    def _read_more(fp=f) -> bytes:
                        fp.seek(4096)
                        return fp.read(65536)

                    enc_err = _check_encoded_blob(probe, st.st_size, _read_more)
                    if enc_err:
                        return f"{enc_err}: {rel}"
                    if st.st_size >= 65536 and _is_raw_encoded_chunk(probe, _read_more):
                        total_encoded += st.st_size
                        if total_encoded > _MAX_ENCODED_TEXT_BYTES:
                            return f"aggregate encoded opaque payloads exceed screening cap ({total_encoded} bytes): {rel}"
                f.seek(0)
                data = f.read()
        except OSError:
            continue
        if fingerprint(data) in upstream:
            return f"copy of a KiCad source file: {rel}"
        is_script = st.st_size <= _MAX_SCRIPT_SCAN_BYTES and (
            head.startswith(b"#!")
            or bool(st.st_mode & 0o111)
            or rel == Path("compile.sh")
            or rel == Path("bin/kicad-cli")
        )
        if is_script:
            script_err = _check_script_content(rel, data)
            if script_err:
                return script_err
    return None

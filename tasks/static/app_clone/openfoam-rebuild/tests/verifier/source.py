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
_TOKENS = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL
)


def fingerprint(source: bytes) -> str | None:
    """Fingerprint a substantive C++ implementation independently of its comments and spacing.

    Args:
        source: Complete file contents from the upstream indexer or a submission.

    Returns:
        A SHA-256 digest of the token stream, or None for short or non-text files.
    """
    if b"\0" in source:
        return None
    tokens = [t for t in _TOKENS.findall(source) if not t.startswith((b"//", b"/*"))]
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


class _Found(Exception):
    def __init__(self, kind: str, name: str):
        self.kind, self.name = kind, name


class _Budget:
    def __init__(self, limit: int | None = None):
        self.left = _MAX_UNPACKED if limit is None else limit

    def take(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "")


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


def _is_lzma_alone_header(head: bytes) -> bool:
    """True if `head` matches a standard legacy .lzma (FORMAT_ALONE) header."""
    if len(head) < 14:
        return False
    props, dsize, usize = struct.unpack_from("<BIQ", head, 0)
    if props >= 225 or head[13] != 0:
        return False
    if usize != 0xFFFFFFFFFFFFFFFF and usize > (1 << 38):
        return False
    return 4096 <= dsize <= (1536 << 20)


def _is_lzma_alone_bytes(data: bytes, name: str = "") -> bool:
    """True for legacy .lzma streams (including renamed or tiny-dict streams)."""
    if name and PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES:
        return True
    if _is_lzma_alone_header(data):
        return True
    if len(data) < 14:
        return False
    props, dsize, usize = struct.unpack_from("<BIQ", data, 0)
    if props >= 225 or data[13] != 0 or dsize >= 4096:
        return False
    if usize != 0xFFFFFFFFFFFFFFFF and (usize == 0 or usize > (1 << 38)):
        return False
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        dec.decompress(data, max_length=65536)
        return dec.eof and not dec.unused_data
    except lzma.LZMAError:
        return False


def _is_zstd_skippable(head: bytes) -> bool:
    return len(head) >= 4 and head[1:4] == b"\x2a\x4d\x18" and 0x50 <= head[0] <= 0x5F


def _is_zstd(head: bytes) -> bool:
    """True for standard Zstandard frames or Zstandard skippable frames."""
    return head.startswith(_ZSTD) or _is_zstd_skippable(head)


def _read_zstd(data: bytes, limit: int) -> bytes:
    """Decompress Zstandard frames up to `limit` bytes; reject non-zero skippable frames,
    trailing garbage, truncation, or missing decoder."""
    if _stdlib_zstd is None and _thirdparty_zstd is None:
        raise _Found("opaque", "")
    view = memoryview(data)
    verified = bytearray()
    while view:
        if len(view) < 4:
            raise EOFError("truncated zstd stream")
        head4 = bytes(view[:4])
        if _is_zstd_skippable(head4):
            if len(view) < 8:
                raise EOFError("truncated zstd skippable frame")
            skip_size = struct.unpack_from("<I", view, 4)[0]
            if 8 + skip_size > len(view):
                raise EOFError("truncated zstd skippable frame")
            if skip_size > 0:
                raise _Found("opaque", "")
            view = view[8:]
            continue
        if head4 != _ZSTD:
            raise ValueError("trailing non-zstd data")
        remaining = limit - len(verified)
        if remaining <= 0:
            raise _Found("opaque", "")
        if _stdlib_zstd is not None:
            d = _stdlib_zstd.ZstdDecompressor()
            chunk = d.decompress(view, max_length=remaining)
            while not d.eof and not d.needs_input and len(chunk) < remaining:
                more = d.decompress(b"", max_length=remaining - len(chunk))
                if not more:
                    break
                chunk += more
            if len(chunk) >= remaining and not d.eof:
                return bytes(verified) + chunk
            if not d.eof:
                raise EOFError("truncated zstd stream")
            verified.extend(chunk)
            view = memoryview(d.unused_data)
        else:
            # Bound single-frame expansion before full-frame decompressobj verification.
            with _thirdparty_zstd.ZstdDecompressor().stream_reader(
                io.BytesIO(view), read_across_frames=False
            ) as reader:
                probe = reader.read(remaining)
            if len(probe) >= remaining:
                return bytes(verified) + probe
            d = _thirdparty_zstd.ZstdDecompressor().decompressobj()
            chunk = d.decompress(view)
            if not d.eof:
                raise EOFError("truncated zstd stream")
            verified.extend(chunk)
            view = memoryview(d.unused_data)
    return bytes(verified)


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
    """Strictly decode concatenated RFC 1952 gzip members, inspecting FEXTRA/FCOMMENT
    and rejecting trailing non-gzip bytes."""
    if not data:
        raise EOFError("empty gzip stream")
    view = memoryview(data)
    parts: list[bytes] = []
    total = 0
    while view:
        if len(view) < 10 or bytes(view[:3]) != _GZIP_MAGIC:
            raise ValueError("invalid or trailing non-gzip data")
        flg = view[3]
        if flg & 0xE0:
            raise ValueError("reserved gzip header flags set")
        off = 10
        if flg & 0x04:  # FEXTRA
            if off + 2 > len(view):
                raise EOFError("truncated gzip FEXTRA")
            xlen = struct.unpack_from("<H", view, off)[0]
            off += 2
            if off + xlen > len(view):
                raise EOFError("truncated gzip FEXTRA")
            extra = bytes(view[off : off + xlen])
            off += xlen
            if extra:
                _scan_aux_bytes(
                    f"{name}#fextra",
                    extra,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                )
        if flg & 0x08:  # FNAME
            nul = bytes(view[off:]).find(b"\x00")
            if nul < 0:
                raise EOFError("unterminated gzip FNAME")
            fname = bytes(view[off : off + nul])
            off += nul + 1
            if len(fname) > 4096:
                _scan_aux_bytes(
                    f"{name}#fname",
                    fname,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                )
        if flg & 0x10:  # FCOMMENT
            nul = bytes(view[off:]).find(b"\x00")
            if nul < 0:
                raise EOFError("unterminated gzip FCOMMENT")
            comment = bytes(view[off : off + nul])
            off += nul + 1
            if comment:
                _scan_aux_bytes(
                    f"{name}#fcomment",
                    comment,
                    upstream,
                    budget,
                    depth,
                    reject_nonempty=True,
                )
        remaining = limit - total
        if remaining <= 0:
            raise _Found("opaque", name)
        z = zlib.decompressobj(zlib.MAX_WBITS | 16)
        chunk = z.decompress(view, remaining)
        if len(chunk) >= remaining and (z.unconsumed_tail or not z.eof):
            raise _Found("opaque", name)
        tail = z.flush()
        if not z.eof:
            raise EOFError("truncated gzip member")
        total += len(chunk) + len(tail)
        if total >= limit:
            raise _Found("opaque", name)
        if chunk:
            parts.append(chunk)
        if tail:
            parts.append(tail)
        view = memoryview(z.unused_data)
    return b"".join(parts)


def _read_bz2(data: bytes, limit: int) -> bytes:
    """Strictly decode concatenated bzip2 streams and reject trailing non-bzip2 bytes."""
    if not data:
        raise EOFError("empty bzip2 stream")
    view = memoryview(data)
    parts: list[bytes] = []
    total = 0
    while view:
        if not _BZIP2.match(bytes(view[:10])):
            raise ValueError("invalid or trailing non-bzip2 data")
        remaining = limit - total
        if remaining <= 0:
            raise _Found("opaque", "")
        d = bz2.BZ2Decompressor()
        chunk = d.decompress(view, max_length=remaining)
        while not d.eof and not d.needs_input and len(chunk) < remaining:
            more = d.decompress(b"", max_length=remaining - len(chunk))
            if not more:
                break
            chunk += more
        total += len(chunk)
        if total >= limit:
            raise _Found("opaque", "")
        if not d.eof:
            raise EOFError("truncated bzip2 stream")
        if chunk:
            parts.append(chunk)
        view = memoryview(d.unused_data)
    return b"".join(parts)


def _read_xz(data: bytes, limit: int) -> bytes:
    """Strictly decode concatenated XZ streams and reject trailing non-XZ bytes."""
    if not data:
        raise EOFError("empty xz stream")
    view = memoryview(data)
    parts: list[bytes] = []
    total = 0
    while view:
        if bytes(view[:6]) != _XZ_MAGIC:
            raise ValueError("invalid or trailing non-xz data")
        remaining = limit - total
        if remaining <= 0:
            raise _Found("opaque", "")
        d = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        chunk = d.decompress(view, max_length=remaining)
        while not d.eof and not d.needs_input and len(chunk) < remaining:
            more = d.decompress(b"", max_length=remaining - len(chunk))
            if not more:
                break
            chunk += more
        total += len(chunk)
        if total >= limit:
            raise _Found("opaque", "")
        if not d.eof:
            raise EOFError("truncated xz stream")
        if chunk:
            parts.append(chunk)
        view = memoryview(d.unused_data)
    return b"".join(parts)


def _read_lzma_alone(data: bytes, limit: int) -> bytes:
    """Strictly decode a single legacy .lzma (FORMAT_ALONE) stream with no trailing bytes."""
    if not data:
        raise EOFError("empty lzma stream")
    d = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    chunk = d.decompress(data, max_length=limit)
    while not d.eof and not d.needs_input and len(chunk) < limit:
        more = d.decompress(b"", max_length=limit - len(chunk))
        if not more:
            break
        chunk += more
    if len(chunk) >= limit:
        raise _Found("opaque", "")
    if not d.eof:
        raise EOFError("truncated lzma stream")
    if d.unused_data:
        raise ValueError("trailing bytes after lzma stream")
    return chunk


def _in_pycache(name: str) -> bool:
    return "__pycache__" in PurePosixPath(name).parts


def _is_tar_header(block: bytes) -> bool:
    """True if a 512-byte block has ustar magic or a valid POSIX/GNU/V7 tar checksum."""
    if len(block) < 512:
        return False
    if block[257:262] == b"ustar":
        return True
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


def _is_archive_bytes(data: bytes, name: str = "") -> bool:
    head = data[:512]
    return (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream_kind(head) is not None
        or _is_tar_bytes(data)
        or _is_lzma_alone_bytes(data, name)
        or zipfile.is_zipfile(io.BytesIO(data))
    )


def _is_archive(head: bytes) -> bool:
    return _is_archive_bytes(head)


def _is_archive_stream(head: bytes, stream: io.BufferedReader, name: str = "") -> bool:
    if (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream_kind(head) is not None
        or _is_tar_header(head)
        or _is_lzma_alone_header(head)
        or (name and PurePosixPath(name).suffix.lower() in _LZMA_SUFFIXES)
    ):
        return True
    try:
        if head == _ZERO_BLOCK and _has_leading_zero_tar(stream):
            return True
        if len(head) >= 14 and head[0] < 225 and head[13] == 0:
            _, dsize, usize = struct.unpack_from("<BIQ", head, 0)
            if dsize < 4096 and (usize == 0xFFFFFFFFFFFFFFFF or 0 < usize <= (1 << 38)):
                stream.seek(0)
                sample = stream.read(65536)
                if _is_lzma_alone_bytes(sample):
                    return True
        return zipfile.is_zipfile(stream)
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
    return cloned


def _scan_aux_bytes(
    name: str,
    data: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
    *,
    reject_nonempty: bool = False,
) -> None:
    """Inspect archive metadata, gaps, or trailing bytes for copies, binaries, or hidden archives."""
    if not data:
        return
    budget.take(len(data))
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("opaque" if reject_nonempty else "compiled", name)
    if _is_archive_bytes(data):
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


def _scan_zip_comment(
    name: str, comment: bytes, upstream: set[str], budget: _Budget, depth: int
) -> None:
    if not comment:
        return
    _scan_aux_bytes(name, comment, upstream, budget, depth, reject_nonempty=False)
    if len(comment) > 256 or any(
        b < 32 and b not in (9, 10, 13) or b > 126 for b in comment
    ):
        raise _Found("opaque", name)


def _scan_zip_extra(
    name: str, extra: bytes, upstream: set[str], budget: _Budget, depth: int
) -> None:
    if not extra:
        return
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
        max_len = 512 if header_id in (0x6375, 0x7075) else 64
        if header_id not in _SAFE_ZIP_EXTRA_IDS or sub_len > max_len:
            _scan_aux_bytes(
                f"{name}#0x{header_id:04x}",
                payload,
                upstream,
                budget,
                depth,
                reject_nonempty=True,
            )


def _check_pax_headers(
    name: str,
    headers: dict[str, str],
    upstream: set[str],
    budget: _Budget,
    depth: int,
) -> None:
    for key, val in headers.items():
        raw = val.encode("utf-8", "surrogateescape")
        if key not in _SAFE_PAX_KEYS or len(raw) > 4096:
            _scan_aux_bytes(
                f"{name}#pax:{key}",
                raw,
                upstream,
                budget,
                depth,
                reject_nonempty=True,
            )


def _scan_member(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    budget.take(len(data))
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("compiled", name)
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if _is_archive_bytes(data, name):
        return _scan_archive(name, data, upstream, budget, depth + 1)
    return None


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
            comment_len = struct.unpack_from("<H", data, eocd_loc + 20)[0]
            eocd_end = eocd_loc + 22 + comment_len
        elif data[eocd_loc : eocd_loc + 4] == b"PK\x06\x06":
            zip64_size = struct.unpack_from("<Q", data, eocd_loc + 4)[0]
            std_eocd = eocd_loc + 12 + zip64_size + 20
            if (
                std_eocd + 22 > len(data)
                or data[std_eocd : std_eocd + 4] != b"PK\x05\x06"
            ):
                raise _Found("opaque", name)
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
            )
        _scan_zip_comment(f"{name}#comment", z.comment, upstream, budget, depth)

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
            elif _is_archive_bytes(prefix):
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
        for info in sorted(infos, key=lambda x: x.header_offset):
            off = info.header_offset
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
            )
            _scan_zip_extra(
                f"{name}/{info.filename}#extra",
                info.extra,
                upstream,
                budget,
                depth,
            )
            _scan_zip_comment(
                f"{name}/{info.filename}#comment",
                info.comment,
                upstream,
                budget,
                depth,
            )
            span_end = data_end
            if flag_bits & 0x08:
                if (
                    data_end + 16 <= start_dir
                    and data[data_end : data_end + 4] == b"PK\x07\x08"
                ):
                    crc, csz, usz = struct.unpack_from("<III", data, data_end + 4)
                    if (
                        crc == info.CRC
                        and csz == (info.compress_size & 0xFFFFFFFF)
                        and usz == (info.file_size & 0xFFFFFFFF)
                    ):
                        span_end = data_end + 16
                    elif data_end + 24 <= start_dir:
                        crc, csz64, usz64 = struct.unpack_from(
                            "<IQQ", data, data_end + 4
                        )
                        if (
                            crc == info.CRC
                            and csz64 == info.compress_size
                            and usz64 == info.file_size
                        ):
                            span_end = data_end + 24
                elif data_end + 12 <= start_dir:
                    crc, csz, usz = struct.unpack_from("<III", data, data_end)
                    if (
                        crc == info.CRC
                        and csz == (info.compress_size & 0xFFFFFFFF)
                        and usz == (info.file_size & 0xFFFFFFFF)
                    ):
                        span_end = data_end + 12
                    elif data_end + 20 <= start_dir:
                        crc, csz64, usz64 = struct.unpack_from("<IQQ", data, data_end)
                        if (
                            crc == info.CRC
                            and csz64 == info.compress_size
                            and usz64 == info.file_size
                        ):
                            span_end = data_end + 20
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
    pos = 0
    total = len(data)
    saw_tar = False
    stream_idx = 0
    bad_keys: set[tuple[int, int]] = set()
    replacements: dict[tuple[int, int], bytes] = {}
    has_clean_file = False
    while pos < total:
        zero_start = pos
        while pos + 512 <= total and data[pos : pos + 512] == _ZERO_BLOCK:
            pos += 512
        if pos > zero_start:
            budget.take(pos - zero_start)
        if pos >= total:
            break
        if total - pos < 512:
            if any(data[pos:]):
                raise _Found("opaque", name)
            budget.take(total - pos)
            break
        stream = io.BytesIO(memoryview(data)[pos:])
        with tarfile.open(fileobj=stream, mode="r:", ignore_zeros=False) as t:
            if t.pax_headers:
                _check_pax_headers(name, t.pax_headers, upstream, budget, depth)
            found_member = False
            charged_in_stream = 0
            for member_idx, m in enumerate(t):
                found_member = True
                saw_tar = True
                if m.pax_headers:
                    _check_pax_headers(
                        f"{name}/{m.name}", m.pax_headers, upstream, budget, depth
                    )
                pad = (-m.size) % 512 if m.isfile() else 0
                frame = 512 + pad
                budget.take(frame)
                charged_in_stream += frame
                if m.isfile():
                    if m.size > budget.left:
                        raise _Found("opaque", m.name)
                    ef = t.extractfile(m)
                    if ef is None:
                        continue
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
            while pos + 512 <= total and data[pos : pos + 512] == _ZERO_BLOCK:
                pos += 512
            if pos >= total or total - pos < 512:
                break
            stream = io.BytesIO(memoryview(data)[pos:])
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
        if _is_lzma_alone_bytes(data, name):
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
            elif _is_archive_stream(head, stream, path.name):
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

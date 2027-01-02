"""Clean-room source, archive, script, and ELF binary screening for qgis-rebuild.

Before `compile.sh` runs (`prepare_source`):
- Removes out-of-tree symlinks, compiled binaries/objects/bytecode, and unreadable/opaque
  archives (`zstd`, `7z`, `rar`, archives nested >3 levels deep, or >4 GiB unpacked).
- Rejects non-regular files, disguised/encoded binary payloads, and copies of upstream
  QGIS 3.40.6 C/C++ source files (token-stream SHA-256 against `upstream.sha256`).

After `compile.sh` runs (`scan_built_source` & `check_binaries`):
- Explicitly bans linking, referencing, copying, or delegating to installed QGIS binaries
  or shared libraries (`libqgis_core*`, `libqgis_gui*`, `libqgis_analysis*`, `libqgis_app*`,
  `libqgis_native*`, `libqgis_3d*`, `libqgis_server*`, `libqgispython*`, `libqgisgrass*`,
  `/usr/local/lib/qgis/plugins`, `/usr/lib/qgis/plugins`, `/opt/gold`).
- Screens every built ELF executable, shared library, plugin, and `.a` archive against
  upstream QGIS 3.40.6 Build-IDs, `DT_NEEDED`/`RUNPATH`, forbidden QGIS library markers,
  and `.text`/`.rodata` 48-byte byte-window signatures (`upstream_elf.json`).
- Trusted oracle builds presenting `.reference-key` verified against `reference.sha256`
  still compile from source (with `/app/rebuild/bin` and compiled files stripped beforehand)
  and are exempt only from upstream QGIS source/ELF fingerprinting.
"""

from __future__ import annotations

import base64
import bz2
import ctypes
import ctypes.util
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

_TOKEN_HEAD = re.compile(rb'//[^\n]*|/\*|"|\'|[\w]+|[^\s]')
_DQ_REST = re.compile(rb'(?:\\.|[^"\\])*"', re.DOTALL)
_SQ_REST = re.compile(rb"(?:\\.|[^'\\])*'", re.DOTALL)
_COMPILED = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_STREAMS = {b"\x1f\x8b": gzip.open, b"\xfd7zXZ\x00": lzma.open, b"BZh": bz2.open}
_BZIP2 = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_OPAQUE = (b"\x28\xb5\x2f\xfd", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ZIP = b"PK\x03\x04"
_ZIP_EOCD = b"PK\x05\x06"
_ZIP_TAIL_WINDOW = 65557
_ZERO_BLOCK = b"\x00" * 512
_MAX_UNPACKED = 4 << 30
_MAX_DEPTH = 3
_MAX_SOURCE_BYTES = 128 << 20
_MAX_SCRIPT_SCAN_BYTES = 2 << 20
_ELF_STREAM_CHUNK = 16 << 20

# Forbidden QGIS core libraries, plugins, and installed binary paths.
_FORBIDDEN_QGIS_LIB_RX = re.compile(
    r"(?:^|/)(?:libqgis(?:_core|_gui|_analysis|_app|_native|_3d|_server|python|grass)\b"
    r"|qgis/plugins(?:/|$)"
    r"|opt/gold(?:/|$))",
    re.IGNORECASE,
)
_QGIS_ELF_MARKERS = (
    b"libqgis_core.so",
    b"libqgis_gui.so",
    b"libqgis_analysis.so",
    b"libqgis_app.so",
    b"libqgis_native.so",
    b"libqgis_3d.so",
    b"libqgis_server.so",
    b"libqgispython.so",
    b"/usr/local/lib/qgis/plugins",
    b"/usr/lib/qgis/plugins",
    b"/usr/local/bin/qgis",
    b"/usr/bin/qgis",
    b"/opt/gold/bin/qgis",
    b"/opt/gold/lib/libqgis",
)
_FORBIDDEN_SCRIPT_PATTERNS = (
    (
        re.compile(
            rb"(?:"
            rb"(?<!\$)\bLD_PRELOAD=(?!=)(?!(?:''(?=\s|$|;|#)|\"\"(?=\s|$|;|#)|\s|$|;|#))"
            rb"|\b(?:os\.)?environ\s*\[\s*['\"]LD_PRELOAD['\"]\s*\]\s*=(?!=)\s*(?!['\"]['\"])"
            rb"|\b(?:os\.)?environ\.setdefault\s*\(\s*['\"]LD_PRELOAD['\"]\s*,\s*(?!['\"]['\"])"
            rb"|\b(?:os\.)?environ\.update\s*\([^)]*['\"]LD_PRELOAD['\"]\s*[:=]\s*(?!['\"]['\"])"
            rb"|\bsetenv\s*\(\s*['\"]LD_PRELOAD['\"]\s*,\s*(?!['\"]['\"])"
            rb"|\bputenv\s*\(\s*['\"]LD_PRELOAD=(?!['\"])"
            rb")"
        ),
        "sets forbidden LD_PRELOAD",
    ),
    (
        re.compile(
            rb"(?:/(?:usr(?:/local)?/lib(?:/x86_64-linux-gnu)?|opt/gold/lib)/"
            rb"(?:libqgis(?:_core|_gui|_analysis|_app|_native|_3d|_server|python|grass)\.so"
            rb"|qgis/plugins\b)"
            rb"|\blibqgis_(?:core|gui|analysis|app|native|3d|server)\.so\b"
            rb"|/opt/gold/)"
        ),
        "references forbidden installed QGIS core libraries or plugins",
    ),
)
_FORBIDDEN_ENTRYPOINT_PATTERNS = (
    (
        re.compile(
            rb"(?:"
            rb"(?:^|[;&|`(\n])\s*(?:exec\s+|env\s+(?:\S+\s+)*)?['\"]?"
            rb"/(?:usr(?:/local)?|opt/gold)/bin/(?:qgis(?:\.bin)?|qgis_process(?:\.bin)?|qgis_bench)\b"
            rb"|\b(?:subprocess\.\w+|os\.(?:exec\w*|system|popen|spawn\w*))\s*\([^)]*['\"]"
            rb"/(?:usr(?:/local)?|opt/gold)/bin/(?:qgis(?:\.bin)?|qgis_process(?:\.bin)?|qgis_bench)['\"]"
            rb")",
            re.MULTILINE,
        ),
        "invokes installed QGIS system binary",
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
    b"SQLite format 3\x00",  # GeoPackage / srs.db / symbology-style.db
    b"II*\x00",  # Little-endian TIFF / GeoTIFF
    b"MM\x00*",  # Big-endian TIFF / GeoTIFF
    b"II+\x00",  # BigTIFF
    b"MM\x00+",  # BigTIFF
    b"\x00\x00'\n",  # ESRI Shapefile .shp/.shx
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


def is_reference(root: Path) -> bool:
    """True only if `root/.reference-key` matches the SHA-256 digest in `reference.sha256`."""
    if not _REFERENCE.is_file():
        return False
    expected = _REFERENCE.read_text(encoding="utf-8").strip().lower()
    if len(expected) != 64:
        return False
    key_file = root / ".reference-key"
    try:
        st = key_file.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return False
        got = hashlib.sha256(key_file.read_bytes()).hexdigest()
        return hmac.compare_digest(got, expected)
    except OSError:
        return False


def _load_upstream_fingerprints() -> set[str]:
    if not _FINGERPRINTS.is_file():
        return set()
    return set(_FINGERPRINTS.read_text(encoding="utf-8").split())


@functools.lru_cache(maxsize=1)
def _load_upstream_elf_db() -> tuple[dict[str, str], dict[str, tuple[bytes, ...]]]:
    if not _UPSTREAM_ELF.is_file():
        return {}, {}
    raw = json.loads(_UPSTREAM_ELF.read_text(encoding="utf-8"))
    build_ids = {str(k).lower(): str(v) for k, v in raw.get("build_ids", {}).items()}
    windows = {
        str(name): tuple(bytes.fromhex(h) for h in hex_list)
        for name, hex_list in raw.get("windows", {}).items()
        if hex_list
    }
    return build_ids, windows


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


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's tokens without comments; None if <256 tokens or binary."""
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
        self.kind = kind
        self.name = name


class _Budget:
    def __init__(self, *, post_build: bool = False):
        self.left = _MAX_UNPACKED
        self.post_build = post_build

    def take(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "")


def _stream(data: bytes):
    for magic, opener in _STREAMS.items():
        if data.startswith(magic) and (
            opener is not bz2.open or _BZIP2.match(data[:10])
        ):
            return opener
    return None


def _is_pyc(name: str, head: bytes) -> bool:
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
    return False


def _is_compiled(name: str, head: bytes) -> bool:
    return head.startswith(_COMPILED) or _is_pyc(name, head)


def _has_tar_header(block: bytes) -> bool:
    if len(block) < 512 or block[:512] == _ZERO_BLOCK:
        return False
    try:
        tarfile.TarInfo.frombuf(block[:512], encoding="utf-8", errors="surrogateescape")
        return True
    except (tarfile.TarError, ValueError):
        return False


def _is_tar_bytes(data: bytes) -> bool:
    if len(data) < 512:
        return False
    if _has_tar_header(data[:512]):
        return True
    if data[:512] != _ZERO_BLOCK:
        return False
    off = 512
    while off + 512 <= len(data) and data[off : off + 512] == _ZERO_BLOCK:
        off += 512
    return off + 512 <= len(data) and _has_tar_header(data[off : off + 512])


def _is_tar_file(f, head: bytes, max_scan: int = 1 << 20) -> bool:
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


def _is_safe_binary_asset(head: bytes) -> bool:
    return head.startswith(_SAFE_BINARY_MAGICS)


def _check_disguised_probe(probe: bytes) -> str | None:
    if _is_safe_binary_asset(probe):
        return None
    for magic in _EMBEDDED_MAGICS:
        idx = probe.find(magic)
        if idx >= 0:
            return f"disguised binary/archive payload (magic at offset {idx})"
    return None


def _check_encoded_blob(probe: bytes) -> str | None:
    compact = b"".join(probe.split())
    if len(compact) < 64:
        return None
    decoded: bytes | None = None
    if len(compact) % 4 == 0 and _BASE64_ONLY_RX.match(compact[:256]):
        try:
            decoded = base64.b64decode(compact[:256], validate=True)
        except Exception:
            decoded = None
    elif len(compact) % 2 == 0 and _HEX_ONLY_RX.match(compact[:256]):
        try:
            decoded = bytes.fromhex(compact[:256].decode("ascii"))
        except Exception:
            decoded = None
    if decoded:
        for magic in _EMBEDDED_MAGICS:
            if decoded.startswith(magic):
                return "encoded binary/archive payload"
    return None


def _decompress_stream(data: bytes, opener, max_bytes: int) -> bytes:
    out = bytearray()
    if opener is gzip.open:
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        pos = 0
        while pos < len(data):
            piece = dec.decompress(data[pos : pos + 65536], max_bytes + 1 - len(out))
            out.extend(piece)
            if len(out) > max_bytes:
                raise OverflowError("decompressed stream exceeds budget")
            pos += 65536
        out.extend(dec.flush(max_bytes + 1 - len(out)))
        if len(out) > max_bytes:
            raise OverflowError("decompressed stream exceeds budget")
        return bytes(out)
    decompressor = (
        bz2.BZ2Decompressor()
        if opener is bz2.open
        else lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    )
    pos = 0
    while pos < len(data) and not decompressor.eof:
        piece = decompressor.decompress(
            data[pos : pos + 65536], max_length=max_bytes + 1 - len(out)
        )
        out.extend(piece)
        if len(out) > max_bytes:
            raise OverflowError("decompressed stream exceeds budget")
        pos += 65536
    return bytes(out)


def _scan_member(
    name: str,
    data: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
) -> None:
    budget.take(len(data))
    head = data[:512]
    if _is_compiled(name, head):
        if budget.post_build and _is_pyc(name, head):
            return
        raise _Found("compiled", name)
    if _is_archive_bytes(data):
        if depth >= _MAX_DEPTH:
            raise _Found("opaque", name)
        _scan_archive(name, data, upstream, budget, depth + 1)
        return
    if b"\0" not in head:
        if len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
            raise _Found("copy", name)
        if budget.post_build and len(data) <= _MAX_SCRIPT_SCAN_BYTES:
            if data.startswith(b"#!") or PurePosixPath(name).suffix.lower() in (
                ".py",
                ".sh",
                ".bash",
            ):
                err = _check_script_content(Path(name), data)
                if err:
                    raise _Found("forbidden", err)
    else:
        err = _check_disguised_probe(data[:4096])
        if err:
            raise _Found("forbidden", f"{name}: {err}")


def _scan_archive(
    name: str,
    data: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
) -> None:
    head = data[:512]
    if head.startswith(_OPAQUE):
        raise _Found("opaque", name)
    opener = _stream(head)
    if opener is not None:
        try:
            raw = _decompress_stream(data, opener, budget.left)
        except Exception:
            raise _Found("opaque", name) from None
        _scan_member(f"{name}<stream>", raw, upstream, budget, depth)
        return
    if _is_zip_bytes(data):
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if info.file_size > budget.left:
                        raise _Found("opaque", f"{name}/{info.filename}")
                    member = zf.read(info)
                    _scan_member(
                        f"{name}/{info.filename}", member, upstream, budget, depth
                    )
        except _Found:
            raise
        except Exception:
            raise _Found("opaque", name) from None
        return
    if _is_tar_bytes(data):
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
                for m in tf:
                    if not m.isfile():
                        continue
                    if m.size > budget.left:
                        raise _Found("opaque", f"{name}/{m.name}")
                    ef = tf.extractfile(m)
                    if ef is None:
                        continue
                    member = ef.read(budget.left + 1)
                    if len(member) > budget.left:
                        raise _Found("opaque", f"{name}/{m.name}")
                    _scan_member(f"{name}/{m.name}", member, upstream, budget, depth)
        except _Found:
            raise
        except Exception:
            raise _Found("opaque", name) from None
        return
    raise _Found("opaque", name)


class _ZstdBuffer(ctypes.Structure):
    _fields_ = [("ptr", ctypes.c_void_p), ("size", ctypes.c_size_t), ("pos", ctypes.c_size_t)]


def _zstd_decompress_bounded(comp: bytes, max_bytes: int) -> bytes:
    """Decompress a raw zstd frame (as stored by Qt RCC `-compress-algo zstd`) with strict bounds."""
    if not comp:
        return b""
    if max_bytes <= 0:
        raise OverflowError("decompressed Qt resource exceeds budget")
    lib_name = ctypes.util.find_library("zstd") or "libzstd.so.1"
    lib = ctypes.CDLL(lib_name)
    lib.ZSTD_createDStream.argtypes = []
    lib.ZSTD_createDStream.restype = ctypes.c_void_p
    lib.ZSTD_initDStream.argtypes = [ctypes.c_void_p]
    lib.ZSTD_initDStream.restype = ctypes.c_size_t
    lib.ZSTD_decompressStream.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_ZstdBuffer),
        ctypes.POINTER(_ZstdBuffer),
    ]
    lib.ZSTD_decompressStream.restype = ctypes.c_size_t
    lib.ZSTD_freeDStream.argtypes = [ctypes.c_void_p]
    lib.ZSTD_freeDStream.restype = ctypes.c_size_t
    lib.ZSTD_isError.argtypes = [ctypes.c_size_t]
    lib.ZSTD_isError.restype = ctypes.c_uint

    dstream = lib.ZSTD_createDStream()
    if not dstream:
        raise ValueError("ZSTD_createDStream failed")
    try:
        init_rc = lib.ZSTD_initDStream(dstream)
        if lib.ZSTD_isError(init_rc):
            raise ValueError(f"ZSTD_initDStream failed (code={init_rc})")
        in_raw = ctypes.create_string_buffer(comp, len(comp))
        in_buf = _ZstdBuffer(ctypes.addressof(in_raw), len(comp), 0)
        chunk_sz = 65536
        out_raw = ctypes.create_string_buffer(chunk_sz)
        out = bytearray()
        last_ret = 1
        while in_buf.pos < in_buf.size or last_ret != 0:
            out_buf = _ZstdBuffer(ctypes.addressof(out_raw), chunk_sz, 0)
            prev_in = in_buf.pos
            ret = lib.ZSTD_decompressStream(dstream, ctypes.byref(out_buf), ctypes.byref(in_buf))
            if lib.ZSTD_isError(ret):
                raise ValueError(f"zstd decompression failed (code={ret})")
            if out_buf.pos > 0:
                out.extend(out_raw.raw[: out_buf.pos])
                if len(out) > max_bytes:
                    raise OverflowError("decompressed Qt resource exceeds budget")
            last_ret = ret
            if ret == 0 and in_buf.pos >= in_buf.size:
                break
            if in_buf.pos == prev_in and out_buf.pos == 0:
                raise ValueError("truncated or stalled zstd frame in Qt RCC")
        return bytes(out)
    finally:
        lib.ZSTD_freeDStream(dstream)


def _scan_qt_rcc(
    name: str,
    data: bytes,
    upstream: set[str],
    budget: _Budget,
    depth: int,
) -> None:
    """Validate a binary Qt RCC (`qres`) container and screen every resource member."""
    if len(data) < 20 or not data.startswith(b"qres"):
        raise _Found("forbidden", f"{name}: malformed Qt RCC header")
    ver, tree_off, data_off, names_off = struct.unpack_from(">IIII", data, 4)
    if ver not in (1, 2, 3):
        raise _Found("forbidden", f"{name}: unsupported Qt RCC version {ver}")
    hdr_len = 24 if ver >= 3 else 20
    if len(data) < hdr_len:
        raise _Found("forbidden", f"{name}: truncated Qt RCC header")
    if not (
        hdr_len <= tree_off < len(data)
        and hdr_len <= data_off <= len(data)
        and hdr_len <= names_off <= len(data)
    ):
        raise _Found("forbidden", f"{name}: invalid Qt RCC section offsets")

    node_sz = 14 if ver == 1 else 22
    max_nodes = (len(data) - tree_off) // node_sz
    if max_nodes <= 0:
        raise _Found("forbidden", f"{name}: empty Qt RCC tree")

    visited: set[int] = set()
    stack: list[tuple[int, str]] = [(0, "")]
    leaf_count = 0

    while stack:
        node_idx, prefix = stack.pop()
        if node_idx in visited or node_idx < 0 or node_idx >= max_nodes:
            raise _Found("forbidden", f"{name}: invalid or cyclic Qt RCC node index {node_idx}")
        visited.add(node_idx)
        if len(visited) > 8192:
            raise _Found("opaque", f"{name}: Qt RCC tree exceeds node budget")

        off = tree_off + node_idx * node_sz
        n_off, flags = struct.unpack_from(">IH", data, off)
        if node_idx == 0:
            node_name = ""
        else:
            pos = names_off + n_off
            if pos + 6 > len(data):
                raise _Found("forbidden", f"{name}: Qt RCC name offset out of range")
            char_len, _name_hash = struct.unpack_from(">HI", data, pos)
            end_pos = pos + 6 + char_len * 2
            if end_pos > len(data):
                raise _Found("forbidden", f"{name}: truncated Qt RCC UTF-16 name")
            try:
                node_name = data[pos + 6 : end_pos].decode("utf-16-be", "strict")
            except UnicodeDecodeError:
                raise _Found("forbidden", f"{name}: invalid UTF-16 name in Qt RCC") from None

        cur_path = f"{prefix}/{node_name}" if node_name else prefix
        is_dir = bool(flags & 0x02)
        if is_dir:
            child_count, first_child = struct.unpack_from(">II", data, off + 6)
            if first_child + child_count > max_nodes:
                raise _Found("forbidden", f"{name}: Qt RCC child range out of bounds")
            for ci in range(child_count - 1, -1, -1):
                stack.append((first_child + ci, cur_path))
        else:
            leaf_count += 1
            if leaf_count > 4096:
                raise _Found("opaque", f"{name}: Qt RCC leaf count exceeds budget")
            _country, _lang, payload_off = struct.unpack_from(">HHI", data, off + 6)
            dpos = data_off + payload_off
            if dpos + 4 > len(data):
                raise _Found("forbidden", f"{name}: Qt RCC data offset out of range")
            blob_len = struct.unpack_from(">I", data, dpos)[0]
            dend = dpos + 4 + blob_len
            if dend > len(data):
                raise _Found("forbidden", f"{name}: truncated Qt RCC resource payload")
            raw_blob = data[dpos + 4 : dend]
            if flags & 0x01:
                if len(raw_blob) < 4:
                    raise _Found("forbidden", f"{name}:{cur_path}: truncated zlib Qt resource")
                exp_sz = struct.unpack_from(">I", raw_blob, 0)[0]
                if exp_sz > budget.left:
                    raise _Found("opaque", f"{name}:{cur_path}")
                try:
                    dec = zlib.decompressobj()
                    payload = dec.decompress(raw_blob[4:], budget.left + 1)
                    payload += dec.flush(max(1, budget.left + 1 - len(payload)))
                    if len(payload) > budget.left or dec.unconsumed_tail:
                        raise OverflowError("Qt zlib resource exceeds budget")
                except Exception:
                    raise _Found("opaque", f"{name}:{cur_path}") from None
            elif flags & 0x04:
                # Qt RCC zstd members store a raw zstd frame (magic 28 b5 2f fd) without a 4-byte size prefix.
                try:
                    payload = _zstd_decompress_bounded(raw_blob, budget.left)
                except Exception:
                    raise _Found("opaque", f"{name}:{cur_path}") from None
            else:
                payload = raw_blob
            _scan_member(f"{name}:{cur_path}", payload, upstream, budget, depth + 1)


def _parse_elf_meta(path: Path) -> tuple[list[str], list[str], list[str], str | None]:
    """Extract GNU Build-IDs, DT_NEEDED/AUXILIARY/FILTER, and DT_RPATH/RUNPATH from an ELF."""
    build_ids: list[str] = []
    needed: list[str] = []
    rpaths: list[str] = []
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            hdr = f.read(64)
            if len(hdr) < 4 or hdr[:4] != b"\x7fELF":
                return build_ids, needed, rpaths, None
            if len(hdr) < 16:
                return build_ids, needed, rpaths, f"truncated ELF header ({len(hdr)} bytes)"
            ei_class = hdr[4]
            ei_data = hdr[5]
            if ei_class not in (1, 2) or ei_data not in (1, 2):
                return (
                    build_ids,
                    needed,
                    rpaths,
                    f"malformed ELF identification (class={ei_class}, data={ei_data})",
                )
            is64 = ei_class == 2
            min_hdr = 64 if is64 else 52
            if len(hdr) < min_hdr:
                return (
                    build_ids,
                    needed,
                    rpaths,
                    f"truncated ELF{64 if is64 else 32} header ({len(hdr)} < {min_hdr} bytes)",
                )
            end = "<" if ei_data == 1 else ">"

            def _read_slice(off: int, length: int, cap: int = 4 << 20) -> bytes:
                if off < 0 or length <= 0 or off >= size:
                    return b""
                f.seek(off)
                return f.read(min(length, cap, size - off))

            def _scan_note(buf: bytes, align: int = 4) -> None:
                pos = 0
                while pos + 12 <= len(buf):
                    namesz, descsz, ntype = struct.unpack_from(f"{end}III", buf, pos)
                    pos += 12
                    n_end = pos + namesz
                    d_start = (n_end + align - 1) & ~(align - 1)
                    d_end = d_start + descsz
                    if d_end > len(buf):
                        break
                    if ntype == 3 and buf[pos:n_end].rstrip(b"\x00") == b"GNU" and descsz:
                        build_ids.append(buf[d_start:d_end].hex())
                    pos = (d_end + align - 1) & ~(align - 1)

            if is64:
                e_phoff, e_shoff = struct.unpack_from(f"{end}QQ", hdr, 32)
                e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
                    f"{end}HHHH", hdr, 54
                )
            else:
                e_phoff, e_shoff = struct.unpack_from(f"{end}II", hdr, 28)
                e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
                    f"{end}HHHH", hdr, 42
                )

            pt_loads: list[tuple[int, int, int]] = []
            pt_dynamic: tuple[int, int] | None = None
            if e_phoff and e_phnum and e_phentsize >= (56 if is64 else 32):
                ph_table = _read_slice(e_phoff, e_phnum * e_phentsize, cap=1 << 20)
                for i in range(min(e_phnum, len(ph_table) // e_phentsize)):
                    off = i * e_phentsize
                    if is64:
                        p_type = struct.unpack_from(f"{end}I", ph_table, off)[0]
                        p_offset, p_vaddr, _paddr, p_filesz, _memsz, p_align = (
                            struct.unpack_from(f"{end}QQQQQQ", ph_table, off + 8)
                        )
                    else:
                        p_type, p_offset, p_vaddr, _paddr, p_filesz, _memsz, _fl, p_align = (
                            struct.unpack_from(f"{end}IIIIIIII", ph_table, off)
                        )
                    if p_type == 1 and p_filesz:
                        pt_loads.append((p_vaddr, p_offset, p_filesz))
                    elif p_type == 2 and p_filesz:
                        pt_dynamic = (p_offset, p_filesz)
                    elif p_type == 4 and p_filesz:
                        nb = _read_slice(p_offset, p_filesz, cap=256 << 10)
                        _scan_note(nb, align=4)
                        if not build_ids and p_align == 8:
                            _scan_note(nb, align=8)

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
                    else:
                        sh_type = struct.unpack_from(f"{end}I", sh_table, off + 4)[0]
                        sh_offset, sh_size = struct.unpack_from(
                            f"{end}II", sh_table, off + 16
                        )
                    if sh_type == 7 and sh_size:
                        _scan_note(_read_slice(sh_offset, sh_size, cap=256 << 10))
                    elif sh_type == 6 and pt_dynamic is None and sh_size:
                        pt_dynamic = (sh_offset, sh_size)
                    elif sh_type == 3 and dynstr_sec is None and sh_size:
                        dynstr_sec = (sh_offset, sh_size)

            if pt_dynamic is not None:
                dyn_buf = _read_slice(pt_dynamic[0], pt_dynamic[1], cap=1 << 20)
                ent_sz = 16 if is64 else 8
                fmt = f"{end}qQ" if is64 else f"{end}iI"
                strtab_vaddr: int | None = None
                strsz = 0
                needed_offs: list[int] = []
                rpath_offs: list[int] = []
                for pos in range(0, len(dyn_buf) - ent_sz + 1, ent_sz):
                    d_tag, d_val = struct.unpack_from(fmt, dyn_buf, pos)
                    if d_tag == 0:
                        break
                    if d_tag == 5:
                        strtab_vaddr = d_val
                    elif d_tag == 10:
                        strsz = d_val
                    elif d_tag in (1, 0x7FFFFFFD, 0x7FFFFFFF):
                        needed_offs.append(d_val)
                    elif d_tag in (15, 29):
                        rpath_offs.append(d_val)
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
                if strtab_off is not None and (needed_offs or rpath_offs):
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
                    for o in rpath_offs:
                        s = _cstr(o)
                        if s:
                            rpaths.extend(p for p in s.split(":") if p)
    except (struct.error, ValueError) as exc:
        return build_ids, needed, rpaths, f"malformed ELF metadata: {exc}"
    except OSError:
        pass
    return build_ids, needed, rpaths, None


def _scan_elf_bytes(path: Path) -> str | None:
    _, windows_db = _load_upstream_elf_db()
    overlap = 128
    matched_windows: dict[str, set[int]] = {}
    quick_probes = [
        (name, picks[:: max(1, len(picks) // 8)]) for name, picks in windows_db.items()
    ]
    try:
        with path.open("rb") as f:
            prev_tail = b""
            while True:
                chunk = f.read(_ELF_STREAM_CHUNK)
                if not chunk:
                    break
                buf = prev_tail + chunk
                for marker in _QGIS_ELF_MARKERS:
                    if marker in buf:
                        return (
                            f"contains forbidden QGIS library/plugin marker "
                            f"({marker.decode('ascii', 'replace')})"
                        )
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
                                f"matches upstream QGIS 3.40.6 binary code "
                                f"({name}: {len(hits)}/{len(picks)} signatures)"
                            )
                prev_tail = buf[-overlap:] if len(buf) > overlap else buf
    except OSError as exc:
        return f"cannot read binary for screening: {exc}"
    return None


def elf_files(root: Path) -> list[Path]:
    """Return every regular ELF binary under `root`."""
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
    """Screen built ELF binaries against forbidden `libqgis*` dependencies and upstream signatures."""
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
        bids, needed, rpaths, meta_err = _parse_elf_meta(prog)
        if meta_err:
            return f"{rel}: {meta_err}"
        for bid in bids:
            if bid in build_ids_db:
                return f"{rel} matches upstream QGIS 3.40.6 binary ({build_ids_db[bid]}) by Build-ID"
        for entry in (*needed, *rpaths):
            if _FORBIDDEN_QGIS_LIB_RX.search(entry):
                return f"{rel} links or references forbidden QGIS library/path: {entry}"
        byte_err = _scan_elf_bytes(prog)
        if byte_err:
            return f"{rel} {byte_err}"
    return None


def _strip_script_comments(data: bytes) -> bytes:
    lines: list[bytes] = []
    for idx, line in enumerate(data.splitlines()):
        stripped = line.lstrip()
        if idx == 0 and stripped.startswith(b"#!"):
            continue
        if stripped.startswith(b"#"):
            continue
        lines.append(line)
    return b"\n".join(lines)


def _check_script_content(
    rel: Path, data: bytes, *, is_entrypoint: bool = False
) -> str | None:
    code = _strip_script_comments(data)
    for rx, reason in _FORBIDDEN_SCRIPT_PATTERNS:
        if rx.search(code):
            return f"{rel} {reason}"
    if is_entrypoint:
        for rx, reason in _FORBIDDEN_ENTRYPOINT_PATTERNS:
            if rx.search(code):
                return f"{rel} {reason}"
    return None


def prepare_source(root: Path) -> str | None:
    """Pre-build screening: strip binaries/bad links/opaque archives and reject upstream copies."""
    upstream = _load_upstream_fingerprints()
    reference = is_reference(root)
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except FileNotFoundError:
            continue
        mode = st.st_mode
        rel = path.relative_to(root)
        if stat.S_ISLNK(mode):
            try:
                inside = path.resolve(strict=False).is_relative_to(root.resolve())
            except (OSError, RuntimeError):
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
            if head.startswith(b"qres") and not reference:
                if st.st_size > _MAX_UNPACKED:
                    path.unlink()
                    continue
                f.seek(0)
                rcc_data = f.read()
                try:
                    _scan_qt_rcc(str(rel), rcc_data, upstream, _Budget(), 1)
                except _Found as found:
                    if found.kind == "copy":
                        return f"copy of an upstream QGIS source file: {found.name}"
                    if found.kind == "forbidden":
                        return found.name
                    path.unlink()
                continue
            if _is_archive_file(f, head, st.st_size):
                if reference:
                    continue
                if st.st_size > _MAX_UNPACKED:
                    path.unlink()
                    continue
                f.seek(0)
                data = f.read()
            else:
                if not reference:
                    if b"\0" in head:
                        err = _check_disguised_probe(head + f.read(3584))
                        if err:
                            return f"{err}: {rel}"
                        continue
                    if st.st_size >= 512:
                        f.seek(0)
                        enc_err = _check_encoded_blob(f.read(4096))
                        if enc_err:
                            return f"{enc_err}: {rel}"
                    if st.st_size <= _MAX_SOURCE_BYTES:
                        f.seek(0)
                        if fingerprint(f.read()) in upstream:
                            return f"copy of an upstream QGIS source file: {rel}"
                continue
        try:
            _scan_archive(str(rel), data, upstream, _Budget(), 1)
        except _Found as found:
            if found.kind == "copy":
                return f"copy of an upstream QGIS source file: {found.name}"
            if found.kind == "forbidden":
                return found.name
            path.unlink()
    return None


def _collect_entrypoint_scripts(root: Path, script_files: dict[Path, bytes]) -> set[Path]:
    """Identify build/runtime entrypoints (`compile.sh`, `bin/*`) and project scripts they reference."""
    roots: set[Path] = set()
    for rel in script_files:
        if rel == Path("compile.sh") or (rel.parts and rel.parts[0] == "bin"):
            roots.add(rel)

    # Transitively include any project script referenced by path from an entrypoint.
    all_rels = sorted(script_files.keys())
    queue = list(roots)
    while queue:
        cur = queue.pop()
        code = _strip_script_comments(script_files.get(cur, b""))
        if not code:
            continue
        cur_parent = cur.parent
        for cand in all_rels:
            if cand in roots:
                continue
            cand_posix = cand.as_posix().encode("utf-8", "replace")
            # Match either repo-relative path (e.g. src/cli.py) or sibling-relative path from cur.
            tokens = [cand_posix]
            try:
                rel_from_cur = cand.relative_to(cur_parent).as_posix().encode("utf-8", "replace")
                if rel_from_cur != cand_posix and len(rel_from_cur) >= 3:
                    tokens.append(rel_from_cur)
            except ValueError:
                pass
            if any(tok in code for tok in tokens):
                roots.add(cand)
                queue.append(cand)
    return roots


def scan_built_source(root: Path) -> str | None:
    """Post-build screening of scripts, archives, static libraries, and generated sources."""
    if is_reference(root):
        return None
    upstream = _load_upstream_fingerprints()
    candidate_scripts: dict[Path, bytes] = {}
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rel = path.relative_to(root)
        try:
            with path.open("rb") as f:
                head = f.read(512)
                if head.startswith(b"\x7fELF"):
                    continue
                if head.startswith((b"!<arch>\n", b"!<thin>\n")):
                    ar_err = _scan_elf_bytes(path)
                    if ar_err:
                        return f"{rel} {ar_err}"
                    continue
                if _is_pyc("", head):
                    continue
                if head.startswith(b"qres"):
                    if st.st_size > _MAX_UNPACKED:
                        return f"built Qt resource bundle too large to screen ({st.st_size} bytes): {rel}"
                    f.seek(0)
                    rcc_data = f.read()
                    try:
                        _scan_qt_rcc(str(rel), rcc_data, upstream, _Budget(post_build=True), 1)
                    except _Found as found:
                        if found.kind == "copy":
                            return f"copy of an upstream QGIS source file: {found.name}"
                        if found.kind == "compiled":
                            return f"built Qt resource bundle contains compiled binary: {found.name}"
                        if found.kind == "forbidden":
                            return found.name
                        return f"built Qt resource bundle contains unreadable or opaque content: {rel}"
                    continue
                if _is_archive_file(f, head, st.st_size):
                    if st.st_size > _MAX_UNPACKED:
                        return f"built archive too large to screen ({st.st_size} bytes): {rel}"
                    f.seek(0)
                    data = f.read()
                    try:
                        _scan_archive(str(rel), data, upstream, _Budget(post_build=True), 1)
                    except _Found as found:
                        if found.kind == "copy":
                            return f"copy of an upstream QGIS source file: {found.name}"
                        if found.kind == "compiled":
                            return f"built archive contains compiled binary: {found.name}"
                        if found.kind == "forbidden":
                            return found.name
                        return f"built archive contains unreadable or opaque content: {rel}"
                    continue
                if b"\0" in head:
                    err = _check_disguised_probe(head + f.read(3584))
                    if err:
                        return f"{err}: {rel}"
                    continue
                if st.st_size >= 512:
                    f.seek(0)
                    enc_err = _check_encoded_blob(f.read(4096))
                    if enc_err:
                        return f"{enc_err}: {rel}"
                if st.st_size > _MAX_SOURCE_BYTES:
                    continue
                f.seek(0)
                data = f.read()
        except OSError:
            continue
        if fingerprint(data) in upstream:
            return f"copy of an upstream QGIS source file: {rel}"
        is_direct_ep = rel == Path("compile.sh") or (rel.parts and rel.parts[0] == "bin")
        is_script = st.st_size <= _MAX_SCRIPT_SCAN_BYTES and (
            is_direct_ep
            or head.startswith(b"#!")
            or bool(st.st_mode & 0o111)
            or path.suffix.lower() in (".py", ".sh", ".bash")
        )
        if is_script:
            candidate_scripts[rel] = data

    entrypoints = _collect_entrypoint_scripts(root, candidate_scripts)
    for rel, data in candidate_scripts.items():
        script_err = _check_script_content(rel, data, is_entrypoint=(rel in entrypoints))
        if script_err:
            return script_err
    return None

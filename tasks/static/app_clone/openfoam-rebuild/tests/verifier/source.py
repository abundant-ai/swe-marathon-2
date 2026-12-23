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
import tarfile
import zipfile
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
_PYC_MAGIC = importlib.util.MAGIC_NUMBER
_STREAMS = {
    b"\x1f\x8b\x08": gzip.open,
    b"\xfd7zXZ\x00": lzma.open,
    b"BZh": bz2.open,
}
_STREAM_COMPRESSORS = {
    gzip.open: gzip.compress,
    lzma.open: lzma.compress,
    bz2.open: bz2.compress,
}
_BZIP2 = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_ZSTD = b"\x28\xb5\x2f\xfd"
_OPAQUE = (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ZIP = b"PK\x03\x04"
_ZERO_BLOCK = b"\x00" * 512
_ZERO_CHUNK = b"\x00" * 65536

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


def _stream(data: bytes):
    for magic, opener in _STREAMS.items():
        if data.startswith(magic) and (
            opener is not bz2.open or _BZIP2.match(data[:10])
        ):
            return opener
    return None


def _is_zstd(head: bytes) -> bool:
    """True for standard Zstandard frames or Zstandard skippable frames."""
    if head.startswith(_ZSTD):
        return True
    return len(head) >= 4 and head[1:4] == b"\x2a\x4d\x18" and 0x50 <= head[0] <= 0x5F


def _read_zstd(data: bytes, limit: int) -> bytes:
    """Decompress Zstandard frames up to `limit` bytes; raise on truncation or missing decoder."""
    if _stdlib_zstd is not None:
        with _stdlib_zstd.open(io.BytesIO(data), "rb") as f:
            return f.read(limit)
    if _thirdparty_zstd is not None:
        with _thirdparty_zstd.ZstdDecompressor().stream_reader(
            io.BytesIO(data), read_across_frames=True
        ) as reader:
            out = reader.read(limit)
        if len(out) >= limit:
            return out
        # Output fit within the bound; verify every frame reached EOF without trailing garbage.
        view = memoryview(data)
        verified = bytearray()
        while view:
            d = _thirdparty_zstd.ZstdDecompressor().decompressobj()
            verified.extend(d.decompress(view))
            if not d.eof:
                raise EOFError("truncated zstd stream")
            view = memoryview(d.unused_data)
        return bytes(verified)
    raise _Found("opaque", "")


def _compress_zstd(data: bytes) -> bytes:
    if _stdlib_zstd is not None:
        return _stdlib_zstd.compress(data)
    if _thirdparty_zstd is not None:
        return _thirdparty_zstd.ZstdCompressor().compress(data)
    raise _Found("opaque", "")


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


def _is_archive_bytes(data: bytes) -> bool:
    head = data[:512]
    return (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream(head) is not None
        or _is_tar_bytes(data)
        or zipfile.is_zipfile(io.BytesIO(data))
    )


def _is_archive(head: bytes) -> bool:
    return _is_archive_bytes(head)


def _is_archive_stream(head: bytes, stream: io.BufferedReader) -> bool:
    if (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream(head) is not None
        or _is_tar_header(head)
    ):
        return True
    try:
        if head == _ZERO_BLOCK and _has_leading_zero_tar(stream):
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


def _scan_member(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    budget.take(len(data))
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("compiled", name)
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if _is_archive_bytes(data):
        return _scan_archive(name, data, upstream, budget, depth + 1)
    return None


def _scan_zip_bytes(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> bytes | None:
    with zipfile.ZipFile(io.BytesIO(data), "r") as z:
        infos = z.infolist()
        prefix_end = min(
            (info.header_offset for info in infos),
            default=max(0, data.rfind(b"PK\x05\x06")),
        )
        prefix = data[:prefix_end] if prefix_end > 0 else b""
        compiled_prefix = False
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
                    _scan_archive(f"{name}#prefix", prefix, upstream, budget, depth + 1)
                except _Found as found:
                    if found.kind == "compiled":
                        compiled_prefix = True
                    else:
                        raise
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
        if not bad_indices and not replacements:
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
        while pos + 512 <= total and data[pos : pos + 512] == _ZERO_BLOCK:
            pos += 512
        if pos >= total:
            break
        if total - pos < 512:
            if any(data[pos:]):
                raise _Found("opaque", name)
            break
        stream = io.BytesIO(memoryview(data)[pos:])
        with tarfile.open(fileobj=stream, mode="r:", ignore_zeros=False) as t:
            found_member = False
            for member_idx, m in enumerate(t):
                found_member = True
                saw_tar = True
                if m.isfile():
                    if m.size > budget.left:
                        raise _Found("opaque", m.name)
                    ef = t.extractfile(m)
                    if ef is None:
                        continue
                    member_data = ef.read(budget.left + 1)
                    if len(member_data) > budget.left:
                        raise _Found("opaque", m.name)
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
        if data.startswith(_ZIP) or zipfile.is_zipfile(io.BytesIO(data)):
            return _scan_zip_bytes(name, data, upstream, budget, depth)
        if _is_zstd(data[:4]):
            inner = _read_zstd(data, budget.left + 1)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            if _is_tar_bytes(inner):
                cleaned = _scan_tar_bytes(name, inner, upstream, budget, depth)
                return None if cleaned is None else _compress_zstd(cleaned)
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            cleaned = _scan_member(inner_name, inner, upstream, budget, depth)
            return None if cleaned is None else _compress_zstd(cleaned)
        opener = _stream(data)
        if opener is not None:
            with opener(io.BytesIO(data)) as f:
                inner = f.read(budget.left + 1)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            compressor = _STREAM_COMPRESSORS[opener]
            if _is_tar_bytes(inner):
                cleaned = _scan_tar_bytes(name, inner, upstream, budget, depth)
                return None if cleaned is None else compressor(cleaned)
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            cleaned = _scan_member(inner_name, inner, upstream, budget, depth)
            return None if cleaned is None else compressor(cleaned)
        if _is_tar_bytes(data):
            return _scan_tar_bytes(name, data, upstream, budget, depth)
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
            elif _is_archive_stream(head, stream):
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

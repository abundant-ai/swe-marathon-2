"""Prepare a fresh build and identify entire upstream implementation files."""

from __future__ import annotations

import bz2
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
_BZIP2 = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_ZSTD = b"\x28\xb5\x2f\xfd"
_OPAQUE = (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ZIP = b"PK\x03\x04"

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


def _is_tar(head: bytes) -> bool:
    return len(head) >= 262 and head[257:262] == b"ustar"


def _is_archive(head: bytes) -> bool:
    return (
        head.startswith((_ZIP, *_OPAQUE))
        or _is_zstd(head)
        or _stream(head) is not None
        or _is_tar(head)
    )


def _scan_member(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> None:
    budget.take(len(data))
    if data.startswith(_COMPILED) or _is_bytecode(name, data[:8]):
        raise _Found("compiled", name)
    if upstream and len(data) <= _MAX_SOURCE_BYTES and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if _is_archive(data[:512]):
        _scan_archive(name, data, upstream, budget, depth + 1)


def _scan_tar_bytes(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> None:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as t:
        for m in t:
            if m.isfile():
                if m.size > budget.left:
                    raise _Found("opaque", m.name)
                ef = t.extractfile(m)
                if ef is None:
                    continue
                member_data = ef.read(budget.left + 1)
                if len(member_data) > budget.left:
                    raise _Found("opaque", m.name)
                _scan_member(f"{name}/{m.name}", member_data, upstream, budget, depth)


def _scan_archive(
    name: str, data: bytes, upstream: set[str], budget: _Budget, depth: int
) -> None:
    """Scan an archive with bounded reads; raise _Found on binaries, copies, or bombs."""
    if depth > _MAX_DEPTH or data.startswith(_OPAQUE):
        raise _Found("opaque", name)
    try:
        if data.startswith(_ZIP):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if not info.is_dir():
                        if info.file_size > budget.left:
                            raise _Found("opaque", info.filename)
                        with z.open(info) as mf:
                            member_data = mf.read(budget.left + 1)
                        if len(member_data) > budget.left:
                            raise _Found("opaque", info.filename)
                        _scan_member(
                            f"{name}/{info.filename}",
                            member_data,
                            upstream,
                            budget,
                            depth,
                        )
            return
        if _is_zstd(data[:4]):
            inner = _read_zstd(data, budget.left + 1)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            if _is_tar(inner[:512]):
                try:
                    _scan_tar_bytes(name, inner, upstream, budget, depth)
                    return
                except tarfile.ReadError:
                    pass
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            _scan_member(inner_name, inner, upstream, budget, depth)
            return
        opener = _stream(data)
        if opener is not None:
            with opener(io.BytesIO(data)) as f:
                inner = f.read(budget.left + 1)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            if _is_tar(inner[:512]):
                try:
                    _scan_tar_bytes(name, inner, upstream, budget, depth)
                    return
                except tarfile.ReadError:
                    pass
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            _scan_member(inner_name, inner, upstream, budget, depth)
            return
        if _is_tar(data[:512]):
            _scan_tar_bytes(name, data, upstream, budget, depth)
            return
    except _Found:
        raise
    except Exception:  # noqa: BLE001 - unreadable or malformed archive rejects the build
        raise _Found("opaque", name)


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
        with path.open("rb") as stream:
            head = stream.read(512)
            if head.startswith(_COMPILED) or _is_bytecode(path.name, head):
                path.unlink()
                continue
            if _is_archive(head):
                rel = str(path.relative_to(root))
                if st.st_size > archive_budget.left:
                    return f"unsupported or unreadable archive: {rel}"
                data = head + stream.read()
                try:
                    _scan_archive(rel, data, upstream, archive_budget, 1)
                except _Found as found:
                    if found.kind == "copy":
                        return f"source matches an upstream OpenFOAM implementation: {found.name}"
                    if found.kind == "opaque":
                        return f"unsupported or unreadable archive: {found.name or rel}"
                    path.unlink()
                continue
            if (
                upstream
                and st.st_size <= _MAX_SOURCE_BYTES
                and _copied(path, head + stream.read(), upstream)
            ):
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

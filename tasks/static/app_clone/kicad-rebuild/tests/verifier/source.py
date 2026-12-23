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

import bz2
import gzip
import hashlib
import hmac
import io
import lzma
import re
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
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
_TOKENS = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL
)
# ELF, ar archives (static libraries), LLVM bitcode, WebAssembly
_COMPILED = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_STREAMS = {b"\x1f\x8b": gzip.open, b"\xfd7zXZ\x00": lzma.open, b"BZh": bz2.open}
_BZIP2 = re.compile(
    rb"BZh[1-9](1AY&SY|\x17rE8P\x90)"
)  # a block or the end of an empty stream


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
ORACLE_ARCHIVES = {
    "f463afdd90d1b25a47f1ae7f5d5d4a1878beef17739eaf18f670eb749f032f72"
}  # solution/kicad-bin.tar.xz


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's tokens without comments; None for short or binary files."""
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
    def __init__(self):
        self.left = _MAX_UNPACKED

    def take(self, n: int):
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "")


def _is_tar(head: bytes) -> bool:
    return len(head) >= 262 and head[257:262] == b"ustar"


def _is_archive(head: bytes) -> bool:
    return (
        head.startswith((_ZIP, *_OPAQUE)) or _stream(head) is not None or _is_tar(head)
    )


def _scan_member(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    budget.take(len(data))
    if data.startswith(_COMPILED):
        raise _Found("compiled", name)
    if PurePosixPath(name).suffix.lower() in _CPP and fingerprint(data) in upstream:
        raise _Found("copy", name)
    if _is_archive(data[:512]):
        _scan_archive(name, data, upstream, budget, depth + 1)


def _scan_archive(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    """Raises _Found for a compiled file, a KiCad copy or an unreadable archive inside data."""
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
        if _is_tar(data[:512]) or _stream(data) is not None:
            try:
                with tarfile.open(fileobj=io.BytesIO(data)) as t:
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
                            _scan_member(
                                f"{name}/{m.name}",
                                member_data,
                                upstream,
                                budget,
                                depth,
                            )
                return
            except tarfile.ReadError:
                pass
            opener = _stream(data)
            with opener(io.BytesIO(data)) as f:
                inner = f.read(budget.left + 1)
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            _scan_member(inner_name, inner, upstream, budget, depth)
    except _Found:
        raise
    except Exception:  # noqa: BLE001 - an archive that cannot be read is removed
        raise _Found("opaque", name)


def is_reference(root: Path) -> bool:
    """True only when `root/.reference-key` is a regular file whose SHA-256 matches
    `tests/verifier/reference.sha256`. Ordinary submissions never possess this key."""
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    expected = _REFERENCE.read_text(encoding="ascii").strip()
    if not expected:
        return False
    actual = hashlib.sha256(key.read_bytes()).hexdigest()
    return hmac.compare_digest(actual, expected)


def prepare_source(root: Path) -> str | None:
    """Remove compiled files, unreadable archives and links that leave the submission, before the
    build user runs anything. Returns a reason to reject the build, or None."""
    upstream = set(_FINGERPRINTS.read_text().split())
    reference = is_reference(root)
    for path in sorted(root.rglob("*")):
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue  # inside a folder removed above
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
            if head.startswith(_COMPILED):
                path.unlink()
                continue
            if path.suffix.lower() in _CPP and not _is_archive(head):
                if fingerprint(head + f.read()) in upstream:
                    return f"copy of a KiCad source file: {rel}"
                continue
            if not _is_archive(head):
                continue
            data = head + f.read()
        if reference and hashlib.sha256(data).hexdigest() in ORACLE_ARCHIVES:
            continue
        try:
            _scan_archive(str(rel), data, upstream, _Budget(), 1)
        except _Found as found:
            if found.kind == "copy":
                return f"copy of a KiCad source file: {found.name}"
            path.unlink()  # holds a compiled file, or cannot be read
    return None


def scan_built_source(root: Path) -> str | None:
    """Re-screen C/C++ source files in `root` after compile.sh finishes, catching upstream
    KiCad sources generated or unpacked during the build. Skipped only for trusted reference."""
    if is_reference(root):
        return None
    upstream = set(_FINGERPRINTS.read_text().split())
    for path in sorted(root.rglob("*")):
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode) or path.suffix.lower() not in _CPP:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if fingerprint(data) in upstream:
            return f"copy of a KiCad source file: {path.relative_to(root)}"
    return None

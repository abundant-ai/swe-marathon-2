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
import importlib.util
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
ORACLE_ARCHIVES = {
    "f463afdd90d1b25a47f1ae7f5d5d4a1878beef17739eaf18f670eb749f032f72"
}  # solution/kicad-bin.tar.xz


def _tokenize(source: bytes) -> list[bytes]:
    """Linear-time C/C++ tokenizer stripping // and /* ... */ comments."""
    tokens: list[bytes] = []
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
            tokens.append(b"/")
            tokens.append(b"*")
            pos = end
        elif tok.startswith(b"//"):
            pos = end
        elif tok == b'"':
            if not no_dq_end:
                qm = dq_match(source, end)
                if qm is not None:
                    tokens.append(source[start : qm.end()])
                    pos = qm.end()
                    continue
                no_dq_end = True
            tokens.append(b'"')
            pos = end
        elif tok == b"'":
            if not no_sq_end:
                qm = sq_match(source, end)
                if qm is not None:
                    tokens.append(source[start : qm.end()])
                    pos = qm.end()
                    continue
                no_sq_end = True
            tokens.append(b"'")
            pos = end
        else:
            tokens.append(tok)
            pos = end
    return tokens


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's tokens without comments; None for short or binary files."""
    if b"\0" in source:
        return None
    tokens = _tokenize(source)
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
    """True if `block` is a valid 512-byte tar header (V7, USTAR, GNU, or PAX)."""
    if len(block) < 512 or block[:512] == _ZERO_BLOCK:
        return False
    if block[257:262] == b"ustar":
        return True
    try:
        tarfile.TarInfo.frombuf(block[:512], encoding="utf-8", errors="surrogateescape")
        return True
    except (tarfile.HeaderError, ValueError):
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


def _scan_tar(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    """Scan all tar streams inside `data` across any zero blocks (catching V7 tars,
    leading-zero-block tars, and concatenated tar -i streams) and reject non-zero trailing
    garbage after tar EOF."""
    off = 0
    n = len(data)
    scanned_any = False
    while off < n:
        while off + 512 <= n and data[off : off + 512] == _ZERO_BLOCK:
            off += 512
        if off >= n:
            break
        if n - off < 512:
            if any(data[off:]):
                raise _Found("opaque", name)
            break
        if not _has_tar_header(data[off : off + 512]):
            raise _Found("opaque", name)
        with tarfile.open(fileobj=io.BytesIO(data[off:]), mode="r:") as t:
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
            step = t.offset
        if step <= 0:
            raise _Found("opaque", name)
        off += step
        scanned_any = True
    if not scanned_any:
        raise _Found("opaque", name)


def _scan_member(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    budget.take(len(data))
    if _is_compiled(name, data[:512]):
        raise _Found("compiled", name)
    if _is_archive_bytes(data):
        _scan_archive(name, data, upstream, budget, depth + 1)
        return
    if b"\0" not in data[:512] and fingerprint(data) in upstream:
        raise _Found("copy", name)


def _scan_archive(name: str, data: bytes, upstream: set, budget: _Budget, depth: int):
    """Raises _Found for a compiled file, a KiCad copy or an unreadable archive inside data."""
    if depth > _MAX_DEPTH or data.startswith(_OPAQUE):
        raise _Found("opaque", name)
    try:
        if _is_zip_bytes(data):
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
        opener = _stream(data)
        if opener is not None:
            with opener(io.BytesIO(data)) as f:
                inner = f.read(budget.left + 1)
            if len(inner) > budget.left:
                raise _Found("opaque", name)
            if _is_tar_bytes(inner):
                _scan_tar(name, inner, upstream, budget, depth)
                return
            inner_name = (
                name.rsplit(".", 1)[0] if "." in PurePosixPath(name).name else name
            )
            _scan_member(inner_name, inner, upstream, budget, depth)
            return
        if _is_tar_bytes(data):
            _scan_tar(name, data, upstream, budget, depth)
            return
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
                if b"\0" not in head and st.st_size <= _MAX_SOURCE_BYTES:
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


def scan_built_source(root: Path) -> str | None:
    """Re-screen text source files in `root` after compile.sh finishes, catching upstream
    KiCad sources generated or unpacked during the build regardless of extension.
    Skipped only for trusted reference."""
    if is_reference(root):
        return None
    upstream = set(_FINGERPRINTS.read_text().split())
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_SOURCE_BYTES:
            continue
        try:
            with path.open("rb") as f:
                head = f.read(512)
                if b"\0" in head:
                    continue
                data = head + f.read()
        except OSError:
            continue
        if fingerprint(data) in upstream:
            return f"copy of a KiCad source file: {path.relative_to(root)}"
    return None

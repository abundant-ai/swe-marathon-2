"""Screen the delivered source before compile.sh runs.

- Native build products (ELF files, static archives, LLVM bitcode, WebAssembly) are deleted, so
  the program is built from what was delivered, never handed in prebuilt.
- A C/C++ file whose token stream (comments and spacing aside) is that of one of OpenSCAD's own
  implementation files rejects the build. upstream.sha256 holds those fingerprints, of
  OpenSCAD's src/ at the pinned commit (src/ext, the vendored third-party code, left out).
- The reference solution is OpenSCAD's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""
from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_CPP = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".inl", ".l", ".y"}
_TOKENS = re.compile(rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL)
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's token stream without comments; None for short or binary files."""
    if b"\0" in source:
        return None
    tokens = [t for t in _TOKENS.findall(source) if not t.startswith((b"//", b"/*"))]
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


def is_reference(root: Path) -> bool:
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    return hashlib.sha256(key.read_bytes()).hexdigest() == _REFERENCE.read_text().strip()


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete native build products and screen the source. Returns (rejection or None, deleted)."""
    upstream = set() if is_reference(root) else set(_FINGERPRINTS.read_text().split())
    deleted = 0
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        rel = path.relative_to(root)
        if stat.S_ISLNK(mode):  # links are kept and never followed by the grader
            continue
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE):
                path.unlink()
                deleted += 1
            elif path.suffix.lower() in _CPP and fingerprint(head + f.read()) in upstream:
                return f"source matches an upstream OpenSCAD implementation file: {rel}", deleted
    return None, deleted

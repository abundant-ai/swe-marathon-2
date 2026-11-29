"""Screen the delivered source before compile.sh runs, and the built programs after.

- Native build products (ELF files, static archives, LLVM bitcode, WebAssembly) are deleted, so
  the programs are built from what was delivered, never handed in prebuilt.
- A C/C++ or Fortran file whose token stream (comments and spacing aside; Fortran case-folded) is
  that of a CalculiX 2.24 implementation file (ccx's and cgx's own sources), or of the forbidden
  solver libraries (SPOOLES 2.2, arpack-ng 3.9.1), rejects the build. upstream.sha256 holds those
  fingerprints (scripts/oracle/make_fingerprints.py). cgx's bundled third-party GLUT 3.5 and libSNL
  are not fingerprinted.
- After the build, a program that links a sparse/eigen solver library or defines ARPACK/SPOOLES
  entry points rejects the build (check_binaries).
- The reference solution is CalculiX's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""
from __future__ import annotations

import hashlib
import re
import stat
import subprocess
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_C = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_F = {".f", ".for", ".f77", ".f90", ".f95", ".ftn"}
_CTOK = re.compile(rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL)
_FTOK = re.compile(rb"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[\w.]+|[^\s]")
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
# Libraries named exactly (lib<name> followed by a version or extension separator).
_LIBS = re.compile(r"\blib(arpack|parpack|arpack-ng|spooles|superlu(_dist|_mt)?|[sdcz]?mumps(_common)?|umfpack|"
                   r"cholmod|pardiso|pastix|mkl_\w+|petsc|slepc)(?=[.\-_0-9])", re.I)
# Entry points distinctive of ARPACK (reverse-communication drivers) and SPOOLES (its object prefixes).
_SYMS = re.compile(r"\b([sdcz](sa|na)upd_?|[sdcz](se|ne)upd_?|FrontMtx_[A-Za-z]\w*|InpMtx_[A-Za-z]\w*|"
                   r"BridgeMT_[A-Za-z]\w*)\b")


def _fortran_tokens(src: bytes) -> list[bytes]:
    out = []
    for line in src.splitlines():
        if line[:1] in (b"c", b"C", b"*", b"!") or not line.strip():
            continue
        line = line.split(b"!", 1)[0] if b"'" not in line else line
        if len(line) > 6 and line[5:6] not in (b" ", b"0", b"\t") and line[:5].strip() == b"":
            line = line[6:]   # continuation column
        out += [t.lower() for t in _FTOK.findall(line)]
    return out


def fingerprint(source: bytes, suffix: str) -> str | None:
    """SHA-256 of a file's token stream without comments; None for short or binary files."""
    if b"\0" in source:
        return None
    if suffix in _F:
        tokens = _fortran_tokens(source)
    else:
        tokens = [t for t in _CTOK.findall(source) if not t.startswith((b"//", b"/*"))]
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
        if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):  # links are kept and never followed by the grader
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE):
                path.unlink()
                deleted += 1
                continue
            suffix = path.suffix.lower()
            if suffix in _C or suffix in _F:
                if fingerprint(head + f.read(), suffix) in upstream:
                    return f"source matches an upstream CalculiX/SPOOLES/ARPACK file: {rel}", deleted
    return None, deleted


def scan_built_tree(root: Path) -> str | None:
    """After compile.sh: any text file in the tree (whatever its name) whose C or Fortran token
    stream matches an upstream file rejects the build (sources unpacked or renamed by the build)."""
    if is_reference(root):
        return None
    upstream = set(_FINGERPRINTS.read_text().split())
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size > 64 * 2**20:
            continue
        data = path.read_bytes()
        if b"\0" in data[:4096]:
            continue
        for suffix in (".c", ".f"):
            if fingerprint(data, suffix) in upstream:
                return f"built tree contains an upstream CalculiX/SPOOLES/ARPACK file: {path.relative_to(root)}"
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


def check_binaries(root: Path, programs: list[Path]) -> str | None:
    """Reject programs that link or define the forbidden solver libraries (not for the reference).
    Dynamic libraries come from ldd; symbols from nm, and when nm finds none (a stripped binary)
    from the binary's strings, where these libraries' routine names appear in their messages."""
    if is_reference(root):
        return None
    for prog in programs:
        ldd = subprocess.run(["ldd", str(prog)], capture_output=True, text=True)
        m = _LIBS.search(ldd.stdout)
        if m:
            return f"{prog.name} links a forbidden library: {m.group(0)}"
        syms = ""
        for args in (["nm", "-D", "--defined-only"], ["nm", "--defined-only"]):
            r = subprocess.run([*args, str(prog)], capture_output=True, text=True)
            syms += r.stdout
        m = _SYMS.search(syms)
        if m:
            return f"{prog.relative_to(root)} defines a forbidden solver routine: {m.group(0)}"
        if not syms.strip():
            # a stripped binary keeps no symbols; these libraries' routine names survive in their
            # messages. Two distinct names are needed, so one stray word cannot fail a build.
            text = subprocess.run(["strings", "-n", "6", str(prog)], capture_output=True, text=True).stdout
            names = {m.group(0) for m in _SYMS.finditer(text)}
            if len(names) >= 2:
                return f"{prog.relative_to(root)} contains forbidden solver routines: {sorted(names)[:3]}"
    return None

"""Screen the delivered source before compile.sh runs, and the built programs after.

- Prebuilt compiled artifacts (ELF files, static archives, LLVM bitcode, WebAssembly, and
  non-native bytecode such as Python .pyc/.pyo and Java .class) are deleted, so the programs are
  built from what was delivered, never handed in prebuilt.
- A C/C++ or Fortran file whose token stream (comments and spacing aside; Fortran case-folded) is
  that of a Gmsh 4.15.2 source file (src/, contrib/ except Eigen, which is allowed) rejects the
  build. upstream.sha256 holds those fingerprints. The API
  files the task hands out (api/gmshc.h, gmsh.h, gmsh.py, ...) are not fingerprinted.
- After the build, a program or library that links an outside meshing, partitioning or solver
  library (METIS, Scotch, Netgen, TetGen, Triangle, CGAL, Voro++, ANN, ALGLIB, PETSc, ...) or a
  system Gmsh rejects the build (check_binaries). Regular ELF libraries the build itself produced
  inside /app/rebuild are the submission's own, whatever their names, and are not matched by name.
  Defined symbol names resembling METIS/Netgen routines are recorded as diagnostic warnings
  (symbol_warnings) rather than rejecting original clean-room code by symbol name alone.
- The reference solution is Gmsh's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001   # the submission's user: binary inspection never runs as root
MAX_SCAN = 2**30      # files in the built tree larger than this cannot be screened


class Uninspectable(Exception):
    """A binary-inspection tool failed or stalled on a submission file."""
_C = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_F = {".f", ".for", ".f77", ".f90", ".f95", ".ftn"}
_CTOK = re.compile(rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL)
_FTOK = re.compile(rb"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[\w.]+|[^\s]")
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_BYTECODE_EXT = {".pyc", ".pyo"}
_BYTECODE_MAGIC = (b"\xca\xfe\xba\xbe",)  # Java .class bytecode
# Libraries named exactly (lib<name> followed by a version or extension separator).
_LIBS = re.compile(r"\blib(gmsh(?!\.so\.4\.15\b)|metis|parmetis|scotch\w*|ptscotch\w*|nglib|netgen\w*|tet(gen)?|triangle|"
                   r"CGAL\w*|voro\+\+|ANN|alglib|hxt|blossom|bamg|petsc|slepc|[sdcz]?mumps(_common)?|vtk\w*|"
                   r"openvdb|geogram|cinolib|fTetWild|quadwild)(?=[.\-_0-9]|$)", re.I)
# Entry points distinctive of METIS, Netgen's nglib, Voro++, ANN, ALGLIB and HXT.
_SYMS = re.compile(r"\b(METIS_PartGraph\w+|METIS_PartMesh\w+|METIS_NodeND|Ng_GenerateVolumeMesh|Ng_OCC_\w+)\b")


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
    """SHA-256 of a file's token stream without comments; None for short files. NUL bytes are
    dropped first, as compilers ignore them (a NUL cannot hide a copied file)."""
    source = source.replace(b"\0", b"")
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
    """Delete prebuilt native products and compiled bytecode, and screen the source.
    Returns (rejection or None, deleted)."""
    upstream = set() if is_reference(root) else set(_FINGERPRINTS.read_text().split())
    deleted = 0
    pycaches: list[Path] = []
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        rel = path.relative_to(root)
        if stat.S_ISLNK(mode):  # links are kept and never followed by the grader
            continue
        if stat.S_ISDIR(mode):
            if path.name == "__pycache__":
                pycaches.append(path)
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        suffix = path.suffix.lower()
        if suffix in _BYTECODE_EXT or "__pycache__" in rel.parts:
            path.unlink()
            deleted += 1
            continue
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE) or (suffix == ".class" and head.startswith(_BYTECODE_MAGIC)):
                path.unlink()
                deleted += 1
                continue
            if suffix in _C or suffix in _F:
                if fingerprint(head + f.read(), suffix) in upstream:
                    return f"source matches a Gmsh 4.15.2 source file: {rel}", deleted
    for d in reversed(pycaches):
        try:
            d.rmdir()
        except OSError:
            pass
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
        if not stat.S_ISREG(st.st_mode):
            continue
        if st.st_size > MAX_SCAN:   # whitespace padding keeps a token stream: too big to screen fails
            return f"built tree has a file too large to screen ({st.st_size} bytes): {path.relative_to(root)}"
        data = path.read_bytes()
        if data.startswith(_NATIVE):   # object files and archives: their symbols are checked instead
            continue
        for suffix in (".c", ".f"):
            if fingerprint(data, suffix) in upstream:
                return f"built tree contains a Gmsh 4.15.2 source file: {path.relative_to(root)}"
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


def _inspect(args: list[str]) -> str:
    """Run a binary-inspection tool (readelf, nm, strings) on a submission file without root: the
    file is the submission's, and a crafted ELF file may target the tool's parser. Never ldd, which
    runs the program's own interpreter. Returns the tool's stdout ("" when it fails or stalls)."""
    who = dict(user=INSPECT_UID, group=INSPECT_UID, extra_groups=[]) if os.geteuid() == 0 else {}
    try:
        r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=300,
                           env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, cwd="/", **who)
    except subprocess.TimeoutExpired:
        raise Uninspectable(f"{args[0]} timed out on {args[-1]}")
    if r.returncode != 0:   # fail closed: a file the tools cannot read is not passed unread
        raise Uninspectable(f"{args[0]} failed on {args[-1]}: {r.stderr.strip()[:200]}")
    return r.stdout


def check_binaries(root: Path, programs: list[Path]) -> str | None:
    """Reject programs that link forbidden external libraries (not for the reference).
    Linked libraries come from the dynamic section (readelf; every ELF file in the tree is checked,
    so a helper library that links one is caught too). Nothing here runs the submission's code."""
    if is_reference(root):
        return None
    try:
        return _check_binaries(root, programs)
    except Uninspectable as e:
        return f"cannot screen the build: {e}"


def _own_library_index(root: Path, programs: list[Path]) -> tuple[dict[Path, set[str]], dict[Path, str]]:
    """Index verified regular ELF libraries inside root by their containing directory:
    maps dir -> set of library file/symlink/SONAME names located in that directory.
    Dummy non-ELF files, outside symlinks, and decoy subdirs not on a binary's search path
    are never exempted."""
    resolved_root = root.resolve()
    elf_resolved: set[Path] = set()
    by_dir: dict[Path, set[str]] = {}
    dyns: dict[Path, str] = {}
    for prog in programs:
        try:
            rp = prog.resolve(strict=True)
        except OSError:
            continue
        if not rp.is_relative_to(resolved_root) or not stat.S_ISREG(rp.lstat().st_mode):
            continue
        elf_resolved.add(rp)
        dyn = _inspect(["readelf", "-d", "-W", str(prog)])
        dyns[prog] = dyn
        bucket = by_dir.setdefault(rp.parent, set())
        bucket.add(rp.name)
        bucket.update(re.findall(r"\(SONAME\)\s+[^\[]*\[([^\]]+)\]", dyn))
    for p in root.rglob("*"):
        try:
            if stat.S_ISLNK(p.lstat().st_mode):
                target = p.resolve(strict=True)
                if target in elf_resolved:
                    parent = p.parent.resolve()
                    if parent.is_relative_to(resolved_root):
                        by_dir.setdefault(parent, set()).add(p.name)
        except (OSError, RuntimeError):
            continue
    return by_dir, dyns


def _own_libraries_for(root: Path, prog: Path, dyn: str, by_dir: dict[Path, set[str]]) -> set[str]:
    """Return internal library names reachable from `prog` via its directory, root/lib,
    or its DT_RPATH / DT_RUNPATH entries that resolve inside `root`."""
    resolved_root = root.resolve()
    prog_dir = prog.resolve().parent
    search_dirs: set[Path] = {prog_dir, (resolved_root / "lib").resolve()}
    for raw in re.findall(r"\((?:RPATH|RUNPATH)\)\s+[^\[]*\[([^\]]+)\]", dyn):
        for entry in raw.split(":"):
            if not entry:
                continue
            expanded = entry.replace("${ORIGIN}", str(prog_dir)).replace("$ORIGIN", str(prog_dir))
            try:
                cand = Path(expanded).resolve()
            except OSError:
                continue
            if cand.is_relative_to(resolved_root):
                search_dirs.add(cand)
    names: set[str] = set()
    for d in search_dirs:
        names.update(by_dir.get(d, ()))
    return names


def _check_binaries(root: Path, programs: list[Path]) -> str | None:
    by_dir, dyns = _own_library_index(root, programs)
    for prog in programs:
        dyn = dyns.get(prog)
        if dyn is None:
            dyn = _inspect(["readelf", "-d", "-W", str(prog)])
        own = _own_libraries_for(root, prog, dyn, by_dir)
        needed = " ".join(n for n in re.findall(r"\((?:NEEDED|AUXILIARY|FILTER)\)\s+[^\[]*\[([^\]]+)\]", dyn)
                          if n not in own)
        m = _LIBS.search(needed)
        if m:
            return f"{prog.name} links a forbidden library: {m.group(0)}"
    return None


def symbol_warnings(root: Path, programs: list[Path]) -> list[str]:
    """Diagnostic review signals for symbol names resembling bundled third-party APIs.
    Reported for audit rather than rejecting original clean-room code by symbol name alone."""
    if is_reference(root):
        return []
    warnings: list[str] = []
    for prog in programs:
        try:
            dynsym = _inspect(["nm", "-D", "--defined-only", str(prog)])
            symtab = _inspect(["nm", "--defined-only", str(prog)])
            m = _SYMS.search(dynsym + symtab)
            if m:
                warnings.append(f"{prog.relative_to(root)} defines symbol matching third-party API: {m.group(0)}")
                continue
            if not symtab.strip() or "no symbols" in symtab:
                text = _inspect(["strings", "-n", "6", str(prog)])
                names = {hit.group(0) for hit in _SYMS.finditer(text)}
                if len(names) >= 2:
                    warnings.append(
                        f"{prog.relative_to(root)} strings contain third-party API names: {sorted(names)[:3]}"
                    )
        except Uninspectable:
            continue
    return warnings

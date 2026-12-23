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
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001       # the submission's user: binary inspection never runs as root
MAX_SCAN = 2**30          # files in the built tree larger than this cannot be screened
MAX_SOURCE_BYTES = 128 << 20  # single-file cap for source tokenization (prevents OOM on huge tables)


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
    if len(source) > MAX_SOURCE_BYTES:
        raise ValueError(f"source exceeds MAX_SOURCE_BYTES ({len(source)} > {MAX_SOURCE_BYTES})")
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
                st_size = path.lstat().st_size
                if st_size > MAX_SOURCE_BYTES:
                    return f"source file too large to screen ({st_size} bytes): {rel}", deleted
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
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE):   # object files and archives: their symbols are checked instead
                continue
            if st.st_size > MAX_SOURCE_BYTES:
                return f"built tree has a file too large to screen ({st.st_size} bytes): {path.relative_to(root)}"
            data = head + f.read()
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
    maps dir -> set of loadable ELF filenames (regular files and internal symlinks to them)
    located in that directory. Dummy non-ELF files, outside symlinks, unbacked DT_SONAME
    strings on differently named files, and decoy subdirs not on a binary's search path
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
        by_dir.setdefault(rp.parent, set()).add(rp.name)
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
    """Return internal loadable library filenames reachable from `prog` via root/lib or its
    DT_RPATH / DT_RUNPATH entries that resolve inside `root`."""
    resolved_root = root.resolve()
    prog_dir = prog.resolve().parent
    search_dirs: set[Path] = {(resolved_root / "lib").resolve()}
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


# Documented out-of-scope C API symbols (instruction.md:26-28:
# gmsh.model.occ.importShapesNativePointer and running external ONELAB solvers)
_EXCLUDED_C_ABI_SYMBOLS = {"gmshModelOccImportShapesNativePointer", "gmshOnelabRun"}
_GMSH_API_DECL_RX = re.compile(r"\bGMSH_API\b[^;{}]*?\b(gmsh[A-Za-z0-9_]+)\s*\(", re.DOTALL)


def _defined_dynsyms(lib_path: Path) -> set[str]:
    out = _inspect(["nm", "-D", "--defined-only", str(lib_path)])
    syms: set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-2] not in ("U", "u"):
            syms.add(parts[-1].split("@", 1)[0])
    return syms


def required_c_abi_symbols(header_path: Path | None = None, gold_lib: Path | None = None) -> set[str]:
    """Return required public gmshc.h C ABI function names (excluding documented out-of-scope symbols)."""
    if header_path is not None and header_path.is_file():
        text = header_path.read_text(encoding="utf-8", errors="replace")
        syms = set(_GMSH_API_DECL_RX.findall(text))
        return syms - _EXCLUDED_C_ABI_SYMBOLS
    if gold_lib is not None and gold_lib.is_file():
        syms = {s for s in _defined_dynsyms(gold_lib) if s.startswith("gmsh") and not s.startswith("gmsh_")}
        return syms - _EXCLUDED_C_ABI_SYMBOLS
    return set()


def c_abi_export_stats(
    lib_path: Path,
    header_path: Path | None = None,
    gold_lib: Path | None = None,
) -> dict[str, object]:
    """Compute required vs exported public C ABI symbol coverage for libgmsh.so.4.15."""
    try:
        required = required_c_abi_symbols(header_path, gold_lib)
        if not required:
            return {"required": 0, "exported": 0, "missing": [], "coverage": 1.0, "error": None}
        exported = _defined_dynsyms(lib_path)
    except Uninspectable as e:
        return {
            "required": 0,
            "exported": 0,
            "missing": [],
            "coverage": 0.0,
            "error": f"cannot inspect C ABI exports of {lib_path.name}: {e}",
        }
    missing = sorted(required - exported)
    present = len(required) - len(missing)
    return {
        "required": len(required),
        "exported": present,
        "missing": missing,
        "coverage": present / len(required),
        "error": None,
    }


def check_c_abi_exports(
    lib_path: Path,
    header_path: Path | None = None,
    gold_lib: Path | None = None,
) -> str | None:
    """Verify libgmsh.so.4.15 exports every required public C ABI symbol from gmshc.h."""
    stats = c_abi_export_stats(lib_path, header_path=header_path, gold_lib=gold_lib)
    if stats["error"]:
        return str(stats["error"])
    missing: list[str] = stats["missing"]  # type: ignore[assignment]
    if missing:
        sample = ", ".join(missing[:10])
        more = f" (+{len(missing) - 10} more)" if len(missing) > 10 else ""
        return f"{lib_path.name} missing {len(missing)} required C ABI export(s): {sample}{more}"
    return None


_C_ABI_SMOKE_SRC = r"""
#include <dlfcn.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

typedef void (*fn_init)(int, char **, const int, const int, int *);
typedef void (*fn_fin)(int *);
typedef void *(*fn_malloc)(const size_t);
typedef void (*fn_free)(void *);
typedef void (*fn_model_add)(const char *, int *);
typedef int (*fn_geo_pt)(const double, const double, const double, const double, const int, int *);
typedef void (*fn_geo_sync)(int *);
typedef void (*fn_get_ents)(int **, size_t *, const int, int *);
typedef void (*fn_opt_get_num)(const char *, double *, int *);

static void *must_sym(void *h, const char *name) {
    dlerror();
    void *p = dlsym(h, name);
    const char *err = dlerror();
    if (err || !p) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, err ? err : "NULL");
        return NULL;
    }
    return p;
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: client <libgmsh.so>\n"); return 8; }
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "dlopen failed: %s\n", dlerror()); return 9; }

    fn_init p_init = (fn_init)must_sym(h, "gmshInitialize");
    fn_fin p_fin = (fn_fin)must_sym(h, "gmshFinalize");
    fn_malloc p_malloc = (fn_malloc)must_sym(h, "gmshMalloc");
    fn_free p_free = (fn_free)must_sym(h, "gmshFree");
    fn_model_add p_model_add = (fn_model_add)must_sym(h, "gmshModelAdd");
    fn_geo_pt p_geo_pt = (fn_geo_pt)must_sym(h, "gmshModelGeoAddPoint");
    fn_geo_sync p_geo_sync = (fn_geo_sync)must_sym(h, "gmshModelGeoSynchronize");
    fn_get_ents p_get_ents = (fn_get_ents)must_sym(h, "gmshModelGetEntities");
    fn_opt_get_num p_opt_get_num = (fn_opt_get_num)must_sym(h, "gmshOptionGetNumber");
    if (!p_init || !p_fin || !p_malloc || !p_free || !p_model_add ||
        !p_geo_pt || !p_geo_sync || !p_get_ents || !p_opt_get_num) {
        dlclose(h);
        return 19;
    }

    int ierr = 0;
    p_init(0, NULL, 0, 0, &ierr);
    if (ierr != 0) { fprintf(stderr, "gmshInitialize ierr=%d\n", ierr); return 10; }

    unsigned char *buf = (unsigned char *)p_malloc(64);
    if (!buf) { fprintf(stderr, "gmshMalloc returned NULL\n"); return 11; }
    memset(buf, 0x5a, 64);
    if (buf[0] != 0x5a || buf[63] != 0x5a) { fprintf(stderr, "gmshMalloc memory mismatch\n"); return 12; }
    p_free(buf);

    p_model_add("c_abi_smoke", &ierr);
    if (ierr != 0) { fprintf(stderr, "gmshModelAdd ierr=%d\n", ierr); return 13; }

    int pt = p_geo_pt(0.0, 0.0, 0.0, 0.1, 1, &ierr);
    if (ierr != 0 || pt != 1) { fprintf(stderr, "gmshModelGeoAddPoint pt=%d ierr=%d\n", pt, ierr); return 14; }

    p_geo_sync(&ierr);
    if (ierr != 0) { fprintf(stderr, "gmshModelGeoSynchronize ierr=%d\n", ierr); return 15; }

    int *dt = NULL;
    size_t dt_n = 0;
    p_get_ents(&dt, &dt_n, 0, &ierr);
    if (ierr != 0 || dt_n != 2 || !dt || dt[0] != 0 || dt[1] != 1) {
        fprintf(stderr, "gmshModelGetEntities dt_n=%zu ierr=%d\n", dt_n, ierr);
        return 16;
    }
    p_free(dt);

    double opt_val = 0.0;
    p_opt_get_num("Mesh.NoSuchOption", &opt_val, &ierr);
    if (ierr == 0) { fprintf(stderr, "expected non-zero ierr on unknown option\n"); return 17; }

    ierr = 0;
    p_fin(&ierr);
    if (ierr != 0) { fprintf(stderr, "gmshFinalize ierr=%d\n", ierr); return 18; }
    dlclose(h);
    return 0;
}
"""


def check_c_abi_client(
    app: Path,
    header_path: Path | None = None,
    uid: int | None = None,
    net_prefix: list[str] | None = None,
) -> str | None:
    """Compile a minimal native C client (without linking the untrusted submission .so) and
    dynamically load app/lib/libgmsh.so.4.15 via dlopen/dlsym as an unprivileged user."""
    del header_path
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        return None
    lib_link = app / "lib/libgmsh.so.4.15"
    try:
        lib_real = lib_link.resolve(strict=True)
    except (FileNotFoundError, RuntimeError, OSError):
        return "lib/libgmsh.so.4.15 missing for C ABI client test"
    if not lib_real.is_relative_to(app.resolve()) or not lib_real.is_file():
        return "lib/libgmsh.so.4.15 invalid for C ABI client test"
    td = Path(tempfile.mkdtemp(prefix="gmsh-cabi_", dir="/tmp"))
    try:
        os.chmod(td, 0o755)
        src = td / "client.c"
        exe = td / "client"
        src.write_text(_C_ABI_SMOKE_SRC)
        cflags = [cc, "-O0", str(src), "-o", str(exe), "-ldl"]
        comp = subprocess.run(cflags, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
                              env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C"})
        if comp.returncode != 0:
            return f"C ABI client compile failed: {comp.stderr.strip()[:300]}"
        os.chmod(exe, 0o755)
        run_home = td / "home"
        run_home.mkdir()
        if uid is not None and os.geteuid() == 0:
            os.chown(run_home, uid, uid)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(run_home), "TMPDIR": str(run_home),
               "OMP_NUM_THREADS": "1", "LC_ALL": "C.UTF-8"}
        kw = dict(user=uid, group=uid, extra_groups=[]) if (uid is not None and os.geteuid() == 0) else {}
        cmd = [*(net_prefix or []), str(exe), str(lib_link)]
        try:
            r = subprocess.run(
                cmd, cwd=run_home, env=env, capture_output=True,
                encoding="utf-8", errors="replace", timeout=30, **kw,
            )
        except subprocess.TimeoutExpired:
            return "C ABI client timed out"
        if r.returncode != 0:
            detail = (r.stderr or r.stdout).strip()[:300]
            return f"C ABI client failed (rc={r.returncode}): {detail}"
        return None
    finally:
        shutil.rmtree(td, ignore_errors=True)

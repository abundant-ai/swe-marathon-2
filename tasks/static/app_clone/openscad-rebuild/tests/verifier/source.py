"""Screen the delivered source before compile.sh runs, and screen built ELF binaries after build.

- Native build products (ELF files, static archives, LLVM bitcode, WebAssembly) are deleted, so
  the program is built from what was delivered, never handed in prebuilt.
- A C/C++ file whose token stream (comments and spacing aside) is that of one of OpenSCAD's own
  implementation files rejects the build. upstream.sha256 holds those fingerprints, of
  OpenSCAD's src/ at the pinned commit (src/ext, the vendored third-party code, left out).
- The geometry must be the submission's own. A C/C++ file with the token stream of a file of
  the geometry kernels OpenSCAD builds on (kernels.sha256: CGAL 6.0.1, Manifold and Clipper2 at
  OpenSCAD's submodule commits, OpenSCAD's copies of CGAL extensions and libtess2) rejects the
  build, and so does source that includes those libraries or Boost.Geometry / Boost.Polygon,
  calls GLU's tessellator, or invokes Qt's polygon set operations (checked in source and via
  ELF dynamic/static symbol tables post-build).
- The reference solution is OpenSCAD's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import hmac
import lzma
import re
import stat
import subprocess
import tarfile
import zipfile
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_KERNELS = Path(__file__).with_name("kernels.sha256")
# Real preprocessor #include directives at line start only (never comments or string literals).
_BANNED_INCLUDE = (
    re.compile(
        rb'(?m)^[ \t]*#\s*include\s*[<"](?:CGAL/|boost/(?:geometry|polygon)[/.]|'
        rb"manifold/(?:manifold|cross_section|polygon|common|linalg|meshIO|vec_view)\.h|"
        rb"clipper2/clipper(?:\.(?:core|engine|offset|minkowski|rectclip|export|version))?\.h)"
    ),
    "includes a third-party geometry library",
)
_BANNED_CODE = [
    (
        re.compile(
            rb"\bgluNewTess\b|\bgluTess(?:BeginPolygon|Vertex|Callback|Property)\b"
        ),
        "uses GLU's tessellator",
    ),
    (
        re.compile(
            rb"\bQ(?:PainterPath|PolygonF?)::(?:united|intersected|subtracted)\b"
        ),
        "uses Qt's polygon set operations",
    ),
]
# Heuristic member-call check is restricted to interpreted languages (e.g. PyQt/PySide);
# compiled C/C++ code is checked authoritatively via post-build ELF symbol screening.
_INTERPRETED = {".py", ".js", ".ts"}
_QT_POLY_TYPE = re.compile(rb"\bQ(?:PainterPath|PolygonF?)\b")
_QT_POLY_METHOD = re.compile(rb"(?:\.|->)\s*(?:united|intersected|subtracted)\s*\(")
_QT_PATH_CTOR_SIMPLIFIED = re.compile(
    rb"\bQPainterPath\s*\([^)]*\)\s*\.\s*simplified\s*\("
)
_QT_PATH_VAR_ASSIGN = re.compile(
    rb"(?m)\b([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*QPainterPath\s*)?=\s*QPainterPath\s*\("
)
_QT_PATH_VAR_ANNOT = re.compile(rb"\b([A-Za-z_][A-Za-z0-9_]*)\s*:\s*QPainterPath\b")
_BANNED_PY_GEOM_MODS = frozenset(
    {
        "trimesh",
        "shapely",
        "pyclipper",
        "manifold3d",
        "CGAL",
        "OCP",
        "cadquery",
        "pymesh",
        "pymeshlab",
        "igl",
        "cork",
        "mapbox_earcut",
        "triangle",
    }
)
_PY_FROM_IMPORT = re.compile(
    rb"(?m)^[ \t]*from[ \t]+([A-Za-z_][A-Za-z0-9_]*)(?:\.[A-Za-z0-9_]+)*[ \t]+import\b"
)
_PY_IMPORT = re.compile(rb"(?m)^[ \t]*import[ \t]+([^\n;#]+)")
_DOC_EXTS = {".md", ".markdown", ".rst", ".adoc", ".txt"}
_BANNED_SYMBOLS = [
    (
        re.compile(
            r"\bQ(?:PainterPath|PolygonF?)::(?:united|intersected|subtracted)\b|"
            r"\bQPainterPath::simplified\b|"
            r"\bQPainterPath::operator(?:[|&-]=?)(?=\s*\()|"
            r"_ZNK?(?:12QPainterPath|8QPolygon|9QPolygonF)(?:6united|11intersected|10subtracted)|"
            r"_ZNK12QPainterPath10simplifiedEv|"
            r"_ZNK12QPainterPath(?:or|an|mi)ERKS_|"
            r"_ZN12QPainterPath(?:oR|aN|mI)ERKS_"
        ),
        "links Qt's polygon set operations",
    ),
    (
        re.compile(
            r"\bgluNewTess\b|\bgluTess(?:BeginPolygon|Vertex|Callback|Property)\b"
        ),
        "links GLU's tessellator",
    ),
    (
        re.compile(
            r"\bboost::(?:geometry|polygon)::|"
            r"_ZNK?5boost(?:8geometry|7polygon)"
        ),
        "links Boost.Geometry / Boost.Polygon",
    ),
    (
        re.compile(
            r"\bCGAL::|\bmanifold::Manifold\b|\bClipper2Lib::|"
            r"_ZNK?4CGAL|_ZNK?8manifold8Manifold|_ZNK?11Clipper2Lib"
        ),
        "links a banned third-party geometry kernel",
    ),
]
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
_HASH_COMMENT = {".py", ".cmake"}
_SCAN = _CPP | {".rs", ".py", ".cmake", ".go", ".zig", ".d", ".java", ".js", ".ts"}
_TOKENS = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL
)
_C_COMMENTS = re.compile(
    rb'(?P<str>R"(?P<delim>[A-Za-z0-9_]{0,16})\(.*?\)(?P=delim)"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    rb"|//[^\n]*|/\*.*?\*/",
    re.DOTALL,
)
_HASH_COMMENTS = re.compile(
    rb'(?P<str>"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|#[^\n]*'
)
_INCLUDE_LEX = re.compile(
    rb'(?P<inc>(?m:^[ \t]*#[ \t]*include[ \t]*(?:<[^>\n]+>|"[^"\n]+")))'
    rb'|(?P<str>R"(?P<delim>[A-Za-z0-9_]{0,16})\(.*?\)(?P=delim)"|"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    rb"|//[^\n]*|/\*.*?\*/",
    re.DOTALL,
)
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_MAX_TEXT_SCAN = 32 << 20


def fingerprint(source: bytes) -> str | None:
    """SHA-256 of a C/C++ file's token stream without comments; None for short or binary files."""
    if b"\0" in source:
        return None
    tokens = [t for t in _TOKENS.findall(source) if not t.startswith((b"//", b"/*"))]
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


def is_reference(root: Path) -> bool:
    """Return True only when root/.reference-key is a regular file whose SHA-256 matches reference.sha256."""
    key = root / ".reference-key"
    if not _REFERENCE.is_file():
        return False
    try:
        st = key.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > 4096:
        return False
    expected = _REFERENCE.read_text(encoding="utf-8").strip()
    if len(expected) != 64:
        return False
    digest = hashlib.sha256(key.read_bytes()).hexdigest()
    return hmac.compare_digest(digest, expected)


def _strip_comments(path: Path, source: bytes, *, strip_strings: bool) -> bytes:
    """Remove comments (and optionally string/char literals) so prose mentions never trigger a ban."""
    pat = _HASH_COMMENTS if path.suffix.lower() in _HASH_COMMENT else _C_COMMENTS

    def repl(m: re.Match[bytes]) -> bytes:
        if m.group("str") is not None:
            return b'""' if strip_strings else m.group("str")
        # Preserve line breaks from multiline /* ... */ comments so directives on the next line stay at line start.
        nl = m.group(0).count(b"\n")
        return b"\n" * nl if nl else b" "

    return pat.sub(repl, source)


def _strip_for_includes(path: Path, source: bytes) -> bytes:
    """Keep line-start #include directives while stripping comments and string literals."""
    spliced = re.sub(rb"\\\r?\n", b"", source)
    no_comments = _strip_comments(path, spliced, strip_strings=False)

    def repl(m: re.Match[bytes]) -> bytes:
        if m.group("inc") is not None:
            return m.group("inc")
        if m.group("str") is not None:
            return b'""'
        nl = m.group(0).count(b"\n")
        return b"\n" * nl if nl else b" "

    return _INCLUDE_LEX.sub(repl, no_comments)


def _is_local_py_module(mod_name: str, path: Path, root: Path | None) -> bool:
    """True when mod_name resolves to a local .py module or package inside the submission."""
    search_dirs: list[Path] = []
    if path.parent.is_dir():
        search_dirs.append(path.parent)
    if root is not None and root.is_dir():
        search_dirs.append(root)
        # Also allow src/ or immediate source subpackages in the submission
        cur = path.parent
        while cur != root and root in cur.parents:
            if cur not in search_dirs:
                search_dirs.append(cur)
            cur = cur.parent
    for d in search_dirs:
        if (d / f"{mod_name}.py").is_file() or (d / mod_name / "__init__.py").is_file():
            return True
    return False


def _banned_py_import(
    path: Path, code_only: bytes, root: Path | None = None
) -> str | None:
    imported: list[str] = []
    for m in _PY_FROM_IMPORT.finditer(code_only):
        imported.append(m.group(1).decode("ascii", errors="ignore"))
    for m in _PY_IMPORT.finditer(code_only):
        for item in m.group(1).split(b","):
            tok = item.strip().split(None, 1)[0] if item.strip() else b""
            top = tok.split(b".", 1)[0].decode("ascii", errors="ignore")
            if top:
                imported.append(top)
    for mod in imported:
        if mod in _BANNED_PY_GEOM_MODS and not _is_local_py_module(mod, path, root):
            return f"imports a third-party geometry library ({mod})"
    return None


def _uses_qt_path_simplified(code_only: bytes) -> bool:
    """True when .simplified() is called on a QPainterPath (avoids false positives on QString.simplified())."""
    if _QT_PATH_CTOR_SIMPLIFIED.search(code_only):
        return True
    path_vars = set(_QT_PATH_VAR_ASSIGN.findall(code_only)) | set(
        _QT_PATH_VAR_ANNOT.findall(code_only)
    )
    for var in path_vars:
        if re.search(rb"\b" + re.escape(var) + rb"\s*\.\s*simplified\s*\(", code_only):
            return True
    return False


def _archive_contains_native(path: Path) -> str | None:
    """Return member name if path is an archive or compressed stream holding a prebuilt native binary."""
    max_members = 512
    try:
        st_size = path.stat().st_size
    except OSError:
        return None
    if st_size < 16:
        return None
    try:
        with path.open("rb") as f:
            head = f.read(16)
            tail_off = max(0, st_size - 65560)
            f.seek(tail_off)
            tail = f.read(65560)
    except OSError:
        return None

    # 1. ZIP archives (including prefixed / self-extracting ZIPs with EOCD PK\x05\x06)
    if head.startswith(b"PK\x03\x04") or b"PK\x05\x06" in tail:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist()[:max_members]:
                    if info.is_dir():
                        continue
                    with zf.open(info, "r") as mf:
                        if mf.read(8).startswith(_NATIVE):
                            return info.filename
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
            pass

    # 2. TAR archives (V7, ustar, GNU, and .tar.gz / .tar.bz2 / .tar.xz)
    is_compressed = head.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00"))
    suffix_l = path.suffix.lower()
    maybe_tar = (
        is_compressed or suffix_l in (".tar", ".tgz", ".tbz2", ".txz") or st_size >= 512
    )
    if maybe_tar:
        try:
            with tarfile.open(path, "r:*") as tf:
                checked = 0
                for member in tf:
                    if checked >= max_members:
                        break
                    if not member.isfile():
                        continue
                    checked += 1
                    ef = tf.extractfile(member)
                    if ef is not None and ef.read(8).startswith(_NATIVE):
                        return member.name
        except (tarfile.TarError, OSError, EOFError, ValueError):
            pass

    # 3. Single-file compressed streams (.gz, .bz2, .xz) wrapping a native binary directly
    if head.startswith(b"\x1f\x8b"):
        try:
            with gzip.open(path, "rb") as gf:
                if gf.read(8).startswith(_NATIVE):
                    return "<gzip-payload>"
        except (OSError, EOFError, ValueError):
            pass
    elif head.startswith(b"BZh"):
        try:
            with bz2.open(path, "rb") as bf:
                if bf.read(8).startswith(_NATIVE):
                    return "<bz2-payload>"
        except (OSError, EOFError, ValueError):
            pass
    elif head.startswith(b"\xfd7zXZ\x00"):
        try:
            with lzma.open(path, "rb") as xf:
                if xf.read(8).startswith(_NATIVE):
                    return "<xz-payload>"
        except (OSError, lzma.LZMAError, EOFError, ValueError):
            pass
    return None


def banned_use(
    path: Path, source: bytes, *, check_code: bool = True, root: Path | None = None
) -> str | None:
    """Why the file uses third-party geometry, or None."""
    if _BANNED_INCLUDE[0].search(_strip_for_includes(path, source)):
        return _BANNED_INCLUDE[1]
    if not check_code:
        return None
    code_only = _strip_comments(path, source, strip_strings=True)
    for pattern, why in _BANNED_CODE:
        if pattern.search(code_only):
            return why
    if path.suffix.lower() == ".py":
        py_why = _banned_py_import(path, code_only, root=root)
        if py_why:
            return py_why
    if (
        path.suffix.lower() in _INTERPRETED
        and _QT_POLY_TYPE.search(code_only)
        and (_QT_POLY_METHOD.search(code_only) or _uses_qt_path_simplified(code_only))
    ):
        return "uses Qt's polygon set operations"
    return None


def _elf_undefined_symbols(elf_path: Path) -> str:
    """Inspect both .dynsym and .symtab undefined symbols unconditionally (covers stripped & unstripped ELFs)."""
    chunks: list[str] = []
    for cmd in (
        ["nm", "-D", "-u", "-C", str(elf_path)],
        ["readelf", "-Ws", str(elf_path)],
        ["nm", "-u", "-C", str(elf_path)],
    ):
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode == 0 and p.stdout.strip():
            chunks.append(p.stdout)
    return "\n".join(chunks)


def screen_symbols_text(sym_text: str) -> str | None:
    """Check symbol-table text for banned third-party geometry library imports."""
    for pattern, why in _BANNED_SYMBOLS:
        if pattern.search(sym_text):
            return why
    return None


def screen_built_artifacts(root: Path) -> str | None:
    """Post-build check on ELF executables/shared libraries inside root (skipped for reference)."""
    if is_reference(root):
        return None
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        try:
            with path.open("rb") as f:
                head = f.read(4)
        except OSError:
            continue
        if head != b"\x7fELF":
            continue
        why = screen_symbols_text(_elf_undefined_symbols(path))
        if why:
            rel = path.relative_to(root)
            return f"{rel} {why}; the geometry must be the submission's own"
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete native build products and screen the source. Returns (rejection or None, deleted)."""
    reference = is_reference(root)
    upstream = set() if reference else set(_FINGERPRINTS.read_text().split())
    kernels = (
        set()
        if reference or not _KERNELS.is_file()
        else set(_KERNELS.read_text().split())
    )
    deleted = 0
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        mode = st.st_mode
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
                continue
            if reference:
                continue
            archived_native = _archive_contains_native(path)
            if archived_native is not None:
                return (
                    f"archive contains prebuilt native binary: {rel} ({archived_native})",
                    deleted,
                )
            if st.st_size > _MAX_TEXT_SCAN or b"\0" in head:
                continue
            sample = f.read(8192)
            if b"\0" in sample:
                continue
            source = head + sample + f.read()
            suffix = path.suffix.lower()
            if suffix in _CPP:
                fp = fingerprint(source)
                if fp in upstream:
                    return (
                        f"source matches an upstream OpenSCAD implementation file: {rel}",
                        deleted,
                    )
                if fp in kernels:
                    return (
                        f"source matches a file of a third-party geometry kernel: {rel}",
                        deleted,
                    )
            # Skip plain documentation/prose files (keep CMakeLists.txt); scan all code/build files.
            if suffix in _DOC_EXTS and path.name != "CMakeLists.txt":
                continue
            why = banned_use(
                path,
                source,
                check_code=(suffix in _SCAN or b"glu" in source),
                root=root,
            )
            if why:
                return (
                    f"{rel} {why}; the geometry must be the submission's own",
                    deleted,
                )
    return None, deleted

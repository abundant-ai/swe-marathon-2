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

import ast
import bz2
import contextlib
import gzip
import hashlib
import hmac
import lzma
import re
import stat
import subprocess
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_KERNELS = Path(__file__).with_name("kernels.sha256")
# Real preprocessor #include / #include_next directives at line start only (never comments or string literals).
_BANNED_INCLUDE = (
    re.compile(
        rb'(?m)^[ \t]*#\s*(?P<dir>include(?:_next)?)\s*[<"](?P<hdr>(?:[^>"\n]*/)?(?:'
        rb"CGAL/|boost/(?:geometry|polygon)[/.]|"
        rb"manifold/(?:manifold|cross_section|polygon|common|linalg|meshIO|vec_view)\.h|"
        rb'clipper2/clipper(?:\.(?:core|engine|offset|minkowski|rectclip|export|version))?\.h)[^>"\n]*)[>"]'
    ),
    "includes a third-party geometry library",
)
_UPSTREAM_HEADER_MARKERS = re.compile(
    rb"\b(?:namespace\s+(?:CGAL|Clipper2Lib)\b|BOOST_GEOMETRY_|BOOST_POLYGON_|"
    rb"CGAL_BEGIN_NAMESPACE\b|MANIFOLD_EXPORT\b)"
)
_INCLUDE_NEXT_DIRECTIVE = re.compile(rb"(?m)^[ \t]*#\s*include_next\b")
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
    # Distinctive internal upstream template/class signatures caught even if statically linked;
    # generic clean-room names like CGAL::Backend::volume() or manifold::Manifold::volume()
    # are NOT flagged unless imported as undefined symbols or via DT_NEEDED.
    (
        re.compile(
            r"\bCGAL::(?:"
            r"Nef_polyhedron_[23]|Surface_mesh|Polyhedron_3|"
            r"Exact_predicates_(?:exact|inexact)_constructions_kernel|"
            r"Epeck|Epick|Lazy_exact_nt|Gmpq|"
            r"Polygon_mesh_processing|Boolean_set_operations_2|"
            r"Arrangement_2|Constrained_Delaunay_triangulation_2|Delaunay_triangulation_2"
            r")\b|"
            r"\bmanifold::(?:"
            r"Manifold::Impl|CrossSection|Boolean3|Triangulate|"
            r"CsgNode|CsgLeafNode|CsgOpNode|MeshGL|MeshRelationD"
            r")\b|"
            r"\bClipper2Lib::(?:"
            r"Clipper64|ClipperD|ClipperBase|ClipperOffset|"
            r"RectClip64|RectClipLines64|PolyTree64|PolyTreeD|MinkowskiSum|BooleanOp"
            r")\b|"
            r"_ZNK?4CGAL(?:"
            r"16Nef_polyhedron_[23]|12Surface_mesh|12Polyhedron_3|"
            r"47Exact_predicates_exact_constructions_kernel|"
            r"49Exact_predicates_inexact_constructions_kernel|"
            r"5Epeck|5Epick|13Lazy_exact_nt|4Gmpq|"
            r"23Polygon_mesh_processing|22Boolean_set_operations|"
            r"13Arrangement_2"
            r")|"
            r"_ZNK?8manifold(?:"
            r"8Manifold4Impl|12CrossSection|8Boolean3|11Triangulate|"
            r"7CsgNode|11CsgLeafNode|9CsgOpNode|6MeshGL"
            r")|"
            r"_ZNK?11Clipper2Lib(?:"
            r"9Clipper64|8ClipperD|11ClipperBase|13ClipperOffset|"
            r"10RectClip64|15RectClipLines64|10PolyTree64|9PolyTreeD|12MinkowskiSum|9BooleanOp"
            r")"
        ),
        "links a banned third-party geometry kernel",
    ),
]
# Any undefined/imported dynamic or static symbol from these namespaces indicates linking an external kernel.
_UNDEFINED_SYM_LINE = re.compile(r"^\s*[Uwv]\s+|\sUND\s+")
_BANNED_IMPORTED_KERNEL_SYMBOLS = re.compile(
    r"\bCGAL::|\bmanifold::|\bClipper2Lib::|"
    r"_ZNK?4CGAL|_ZNK?8manifold|_ZNK?11Clipper2Lib"
)
_BANNED_DT_NEEDED = re.compile(
    r"\(NEEDED\)\s+Shared library:\s*\[([^\]]*lib(?:CGAL|manifold|Clipper2|clipper2|polyclipping|tess2)\b[^\]]*)\]"
)
_ELF_SONAME_RE = re.compile(r"\(SONAME\)\s+Library soname:\s*\[([^\]]+)\]")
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
    rb'(?P<inc>(?m:^[ \t]*#[ \t]*include(?:_next)?[ \t]*(?:<[^>\n]+>|"[^"\n]+")))'
    rb'|(?P<str>R"(?P<delim>[A-Za-z0-9_]{0,16})\(.*?\)(?P=delim)"|"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    rb"|//[^\n]*|/\*.*?\*/",
    re.DOTALL,
)
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_MAX_TEXT_SCAN = 32 << 20
_MAX_ARCHIVE_SCAN_BYTES = 256 << 20
_BUDGET_SENTINEL = "<archive-scan-budget-exceeded>"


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


def _load_fingerprint_sets() -> tuple[set[str], set[str]]:
    upstream = (
        set(_FINGERPRINTS.read_text().split()) if _FINGERPRINTS.is_file() else set()
    )
    kernels = set(_KERNELS.read_text().split()) if _KERNELS.is_file() else set()
    return upstream, kernels


def _regular_files_under(root: Path) -> list[tuple[str, Path]]:
    """Return [(posix_relpath, path)] for all regular (non-symlink) files strictly inside root."""
    out: list[tuple[str, Path]] = []
    try:
        root_res = root.resolve()
    except OSError:
        return out
    for p in root.rglob("*"):
        try:
            st = p.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        try:
            rel = p.resolve().relative_to(root_res)
        except (OSError, ValueError):
            continue
        out.append((rel.as_posix(), p))
    return out


def _is_clean_local_header(
    hdr_path: Path,
    root_res: Path,
    upstream: set[str],
    kernels: set[str],
) -> bool:
    """True when hdr_path is a non-symlink regular file inside root that is not upstream/wrapper code."""
    try:
        st = hdr_path.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_size == 0
            or st.st_size > _MAX_TEXT_SCAN
        ):
            return False
        if not hdr_path.resolve().is_relative_to(root_res):
            return False
        raw = hdr_path.read_bytes()
    except OSError:
        return False
    if b"\0" in raw:
        return False
    fp = fingerprint(raw)
    if fp is not None and (fp in upstream or fp in kernels):
        return False
    stripped = _strip_for_includes(hdr_path, raw)
    if _INCLUDE_NEXT_DIRECTIVE.search(stripped):
        return False
    code_only = _strip_comments(hdr_path, raw, strip_strings=True)
    return not _UPSTREAM_HEADER_MARKERS.search(code_only)


def _is_local_header(
    inc_target: str,
    path: Path,
    root: Path | None,
    *,
    local_files: list[tuple[str, Path]] | None = None,
    upstream: set[str] | None = None,
    kernels: set[str] | None = None,
) -> bool:
    """True when an #include target resolves to a clean-room regular file inside root."""
    if root is None or not root.is_dir():
        return False
    norm = inc_target.replace("\\", "/").lstrip("./")
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        return False
    try:
        root_res = root.resolve()
    except OSError:
        return False
    if upstream is None or kernels is None:
        upstream, kernels = _load_fingerprint_sets()

    # Check direct relative locations first (path.parent, root, root/src, root/include)
    candidates: list[Path] = []
    seen_paths: set[Path] = set()
    for base in (path.parent, root, root / "src", root / "include"):
        if base.is_dir():
            cand = base / norm
            if cand not in seen_paths:
                seen_paths.add(cand)
                candidates.append(cand)
    # Also allow any subdirectory include root (e.g. -Isrc/geom) inside root
    files = local_files if local_files is not None else _regular_files_under(root)
    suffix = "/" + norm
    for rel_posix, p in files:
        if (rel_posix == norm or rel_posix.endswith(suffix)) and p not in seen_paths:
            seen_paths.add(p)
            candidates.append(p)
    return any(
        _is_clean_local_header(c, root_res, upstream, kernels) for c in candidates
    )


_LOCAL_PY_EXT_SUFFIXES = frozenset({".py", ".c", ".cc", ".cpp", ".cxx", ".pyx", ".rs"})
_LOCAL_PY_EXT_NAMES = frozenset({"setup.py", "pyproject.toml", "CMakeLists.txt"})


def _is_local_py_source_file(fname: str) -> bool:
    """True when fname is a Python or compiled C/C++/Cython/Rust extension source/build file."""
    return (
        fname in _LOCAL_PY_EXT_NAMES
        or Path(fname).suffix.lower() in _LOCAL_PY_EXT_SUFFIXES
    )


def _is_local_py_module(
    mod_name: str,
    path: Path,
    root: Path | None,
    *,
    local_files: list[tuple[str, Path]] | None = None,
) -> bool:
    """True when mod_name resolves to a local .py module, top-level native extension source, package, or PEP-420 namespace."""
    if root is not None and root.is_dir():
        try:
            root_res = root.resolve()
        except OSError:
            return False
        files = local_files if local_files is not None else _regular_files_under(root)
        for rel_posix, p in files:
            parts = rel_posix.split("/")
            fname = parts[-1]
            fp = Path(fname)
            # Matches top-level/nested <mod>.py or compiled native extension source
            # (<mod>.c/.cc/.cpp/.cxx/.pyx/.rs), e.g. root/triangle.cpp or root/src/triangle.cpp.
            is_mod_file = (
                fp.stem == mod_name and fp.suffix.lower() in _LOCAL_PY_EXT_SUFFIXES
            )
            # Matches regular packages (<mod>/__init__.py), PEP-420 namespace packages
            # (<root>/.../<mod>/.../*.py), and local native extension packages
            # (<root>/.../<mod>/.../{*.c,*.cc,*.cpp,*.cxx,*.pyx,*.rs,setup.py,pyproject.toml,CMakeLists.txt}).
            is_pkg_file = mod_name in parts[:-1] and _is_local_py_source_file(fname)
            if is_mod_file or is_pkg_file:
                try:
                    if stat.S_ISREG(p.lstat().st_mode) and p.resolve().is_relative_to(
                        root_res
                    ):
                        return True
                except OSError:
                    continue
        return False
    if path.parent.is_dir():
        for ext in _LOCAL_PY_EXT_SUFFIXES:
            cand = path.parent / f"{mod_name}{ext}"
            try:
                if stat.S_ISREG(cand.lstat().st_mode):
                    return True
            except OSError:
                continue
        for cand in (path.parent / mod_name / "__init__.py",):
            try:
                if stat.S_ISREG(cand.lstat().st_mode):
                    return True
            except OSError:
                continue
        ns_dir = path.parent / mod_name
        try:
            if not ns_dir.is_symlink() and ns_dir.is_dir():
                for cand in ns_dir.rglob("*"):
                    if not _is_local_py_source_file(cand.name):
                        continue
                    try:
                        if stat.S_ISREG(cand.lstat().st_mode):
                            return True
                    except OSError:
                        continue
        except OSError:
            pass
    return False


def _banned_py_import(
    path: Path,
    code_only: bytes,
    root: Path | None = None,
    *,
    local_files: list[tuple[str, Path]] | None = None,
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
        if mod in _BANNED_PY_GEOM_MODS and not _is_local_py_module(
            mod, path, root, local_files=local_files
        ):
            return f"imports a third-party geometry library ({mod})"
    return None


_QT_POLY_TYPE_NAMES = frozenset({"QPainterPath", "QPolygon", "QPolygonF"})
_QT_SAFE_GEOM_TYPES = frozenset(
    {"QRect", "QRectF", "QRegion", "QSize", "QSizeF", "QString", "set", "frozenset"}
)
_QT_POLY_SET_METHODS = frozenset({"united", "intersected", "subtracted"})
_QT_SAFE_RETURN_METHODS = frozenset(
    {
        "rect",
        "geometry",
        "frameGeometry",
        "boundingRect",
        "controlPointRect",
        "viewport",
        "contentsRect",
        "visualRect",
        "cursorRect",
        "exposedRect",
        "clipBoundingRect",
        "toRect",
        "toAlignedRect",
        "marginsAdded",
        "marginsRemoved",
    }
)
_QT_PROPAGATE_METHODS = frozenset(
    {"united", "intersected", "subtracted", "translated", "normalized", "adjusted"}
)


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


def _uses_qt_poly_ops_py(source: bytes) -> bool | None:
    """AST-based check for Qt polygon/path set operations in Python files.

    Tracks variable, attribute, parameter, and return types so legitimate QRect/QRectF/QRegion
    operations (e.g. dirty-region union) pass even when QPainterPath is imported in the same file,
    while QPainterPath/QPolygon/QPolygonF set operations are still rejected. Returns None on
    SyntaxError so the caller can fall back to the regex heuristic.
    """
    try:
        tree = ast.parse(source.decode("utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return None

    aliases: dict[str, str] = {}
    mentions_poly = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                orig = alias.name
                bound = alias.asname or orig
                if orig in _QT_POLY_TYPE_NAMES:
                    aliases[bound] = orig
                    mentions_poly = True
                elif orig in _QT_SAFE_GEOM_TYPES:
                    aliases[bound] = orig
        elif isinstance(node, ast.Name):
            if node.id in _QT_POLY_TYPE_NAMES:
                mentions_poly = True
        elif isinstance(node, ast.Attribute) and node.attr in _QT_POLY_TYPE_NAMES:
            mentions_poly = True

    if not mentions_poly:
        return False

    def _canonical_type(name: str) -> str:
        return aliases.get(name, name)

    # Track locally defined classes: subclasses of Qt polygon/path types are "poly";
    # other locally defined classes (e.g. custom Bounds/Rect/Mesh) are "safe".
    local_poly_classes: set[str] = set()
    local_safe_classes: set[str] = set()
    class_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]

    def _base_is_poly(base: ast.expr) -> bool:
        if isinstance(base, ast.Name):
            c = _canonical_type(base.id)
            return c in _QT_POLY_TYPE_NAMES or base.id in local_poly_classes
        if isinstance(base, ast.Attribute):
            c = _canonical_type(base.attr)
            return c in _QT_POLY_TYPE_NAMES or base.attr in local_poly_classes
        return False

    for _ in range(max(1, len(class_nodes))):
        changed = False
        for cls_node in class_nodes:
            if cls_node.name in local_poly_classes:
                continue
            if any(_base_is_poly(b) for b in cls_node.bases):
                local_poly_classes.add(cls_node.name)
                changed = True
        if not changed:
            break
    for cls_node in class_nodes:
        if cls_node.name not in local_poly_classes:
            local_safe_classes.add(cls_node.name)

    def _kind_from_name(name: str) -> str | None:
        canon = _canonical_type(name)
        if canon in _QT_POLY_TYPE_NAMES or name in local_poly_classes:
            return "poly"
        if canon in _QT_SAFE_GEOM_TYPES or name in local_safe_classes:
            return "safe"
        return None

    def _kind_from_annotation(ann: ast.AST | None) -> str | None:
        if ann is None:
            return None
        if isinstance(ann, ast.Constant):
            if ann.value is None:
                return None
            if isinstance(ann.value, str):
                try:
                    sub = ast.parse(ann.value, mode="eval").body
                except (SyntaxError, ValueError):
                    return None
                return _kind_from_annotation(sub)
            return None
        if isinstance(ann, ast.Name):
            return _kind_from_name(ann.id)
        if isinstance(ann, ast.Attribute):
            return _kind_from_name(ann.attr)
        if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
            kinds = {
                k
                for k in (
                    _kind_from_annotation(ann.left),
                    _kind_from_annotation(ann.right),
                )
                if k is not None
            }
            if "poly" in kinds:
                return "poly"
            return "safe" if kinds == {"safe"} else None
        if isinstance(ann, ast.Subscript):
            outer = (
                ann.value.id
                if isinstance(ann.value, ast.Name)
                else ann.value.attr
                if isinstance(ann.value, ast.Attribute)
                else ""
            )
            if (
                outer == "Annotated"
                and isinstance(ann.slice, ast.Tuple)
                and ann.slice.elts
            ):
                return _kind_from_annotation(ann.slice.elts[0])
            if outer in {"Optional", "Union"}:
                elts = (
                    list(ann.slice.elts)
                    if isinstance(ann.slice, ast.Tuple)
                    else [ann.slice]
                )
                kinds = {k for e in elts if (k := _kind_from_annotation(e)) is not None}
                if "poly" in kinds:
                    return "poly"
                return "safe" if kinds == {"safe"} else None
        return None

    fn_returns: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            rk = _kind_from_annotation(node.returns)
            if rk is not None:
                fn_returns[node.name] = rk

    def _expr_kind(expr: ast.AST, env: dict[str, str]) -> str | None:
        if isinstance(expr, ast.IfExp):
            kinds = {
                _expr_kind(expr.body, env),
                _expr_kind(expr.orelse, env),
            }
            if "poly" in kinds:
                return "poly"
            return "safe" if kinds == {"safe"} else None
        if isinstance(expr, ast.Name):
            if expr.id in env:
                return env[expr.id]
            return _kind_from_name(expr.id)
        if isinstance(expr, ast.Attribute):
            if isinstance(expr.value, ast.Name) and expr.value.id in {"self", "cls"}:
                val = env.get(f"{expr.value.id}.{expr.attr}")
                if val is not None:
                    return val
            if _kind_from_name(expr.attr) == "poly":
                return "poly"
            return None
        if isinstance(expr, ast.Call):
            fn = expr.func
            if isinstance(fn, ast.Name):
                ek = env.get(fn.id)
                if ek in {"poly", "safe"}:
                    return ek
                k = _kind_from_name(fn.id)
                if k is not None:
                    return k
                return fn_returns.get(fn.id)
            if isinstance(fn, ast.Attribute):
                k = _kind_from_name(fn.attr)
                if k is not None:
                    return k
                if fn.attr in _QT_SAFE_RETURN_METHODS:
                    return "safe"
                recv_k = _expr_kind(fn.value, env)
                if fn.attr in _QT_PROPAGATE_METHODS:
                    return recv_k
                if (
                    fn.attr in {"simplified", "toFillPolygon", "toReversed"}
                    and recv_k == "poly"
                ):
                    return "poly"
                return fn_returns.get(fn.attr)
        return None

    # Infer unannotated function return kinds (e.g. `def make_path(): return QPainterPath()`)
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name not in fn_returns
        ):
            ret_kinds: set[str] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    rk = _expr_kind(sub.value, {})
                    if rk in {"poly", "safe"}:
                        ret_kinds.add(rk)
            if "poly" in ret_kinds:
                fn_returns[node.name] = "poly"
            elif ret_kinds == {"safe"}:
                fn_returns[node.name] = "safe"

    def _bind_target(target: ast.AST, kind: str | None, env: dict[str, str]) -> None:
        val = kind or "unknown"
        if isinstance(target, ast.Name):
            env[target.id] = val
        elif (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id in {"self", "cls"}
        ):
            env[f"{target.value.id}.{target.attr}"] = val

    def _check_expr(expr: ast.AST | None, env: dict[str, str]) -> bool:
        if expr is None:
            return False
        if isinstance(expr, ast.Lambda):
            child_env = dict(env)
            for a in (
                expr.args.posonlyargs
                + expr.args.args
                + expr.args.kwonlyargs
                + ([expr.args.vararg] if expr.args.vararg else [])
                + ([expr.args.kwarg] if expr.args.kwarg else [])
            ):
                child_env[a.arg] = "unknown"
            return _check_expr(expr.body, child_env)
        if isinstance(expr, ast.Attribute):
            if (
                expr.attr in (_QT_POLY_SET_METHODS | {"simplified"})
                and _expr_kind(expr.value, env) == "poly"
            ):
                return True
            return _check_expr(expr.value, env)
        if isinstance(expr, ast.Call):
            if (
                isinstance(expr.func, ast.Name)
                and expr.func.id == "getattr"
                and len(expr.args) >= 2
                and isinstance(expr.args[1], ast.Constant)
                and isinstance(expr.args[1].value, str)
                and expr.args[1].value in (_QT_POLY_SET_METHODS | {"simplified"})
                and _expr_kind(expr.args[0], env) == "poly"
            ):
                return True
            if isinstance(expr.func, ast.Attribute):
                method = expr.func.attr
                recv_k = _expr_kind(expr.func.value, env)
                if method == "simplified" and recv_k == "poly":
                    return True
                if method in _QT_POLY_SET_METHODS:
                    if recv_k == "poly":
                        return True
                    if any(_expr_kind(a, env) == "poly" for a in expr.args) or any(
                        _expr_kind(kw.value, env) == "poly" for kw in expr.keywords
                    ):
                        return True
            if _check_expr(expr.func, env):
                return True
            if any(_check_expr(a, env) for a in expr.args):
                return True
            return any(_check_expr(kw.value, env) for kw in expr.keywords)
        if (
            isinstance(expr, ast.BinOp)
            and isinstance(expr.op, (ast.BitOr, ast.BitAnd, ast.Sub))
            and (
                _expr_kind(expr.left, env) == "poly"
                or _expr_kind(expr.right, env) == "poly"
            )
        ):
            return True
        for child in ast.iter_child_nodes(expr):
            if _check_expr(child, env):
                return True
        return False

    def _collect_class_attrs(
        cls_node: ast.ClassDef, base_env: dict[str, str]
    ) -> dict[str, str]:
        attrs: dict[str, str] = {}
        cls_kind = (
            "poly"
            if cls_node.name in local_poly_classes
            else "safe"
            if cls_node.name in local_safe_classes
            else None
        )
        if cls_kind is not None:
            attrs["self"] = cls_kind
            attrs["cls"] = cls_kind
        for stmt in cls_node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                k = _kind_from_annotation(stmt.annotation) or (
                    _expr_kind(stmt.value, base_env) if stmt.value else None
                )
                if k:
                    attrs[f"self.{stmt.target.id}"] = k
                    attrs[f"cls.{stmt.target.id}"] = k
            elif (
                isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
                and stmt.name == "__init__"
            ):
                init_env = dict(base_env)
                if cls_kind is not None:
                    init_env["self"] = cls_kind
                    init_env["cls"] = cls_kind
                for a in stmt.args.posonlyargs + stmt.args.args + stmt.args.kwonlyargs:
                    ak = _kind_from_annotation(a.annotation)
                    if ak:
                        init_env[a.arg] = ak
                for sub in ast.walk(stmt):
                    if isinstance(sub, ast.AnnAssign):
                        ak = _kind_from_annotation(sub.annotation) or (
                            _expr_kind(sub.value, init_env) if sub.value else None
                        )
                        if ak:
                            _bind_target(sub.target, ak, attrs)
                    elif isinstance(sub, ast.Assign) and len(sub.targets) == 1:
                        vk = _expr_kind(sub.value, init_env)
                        if vk:
                            _bind_target(sub.targets[0], vk, attrs)
        return attrs

    def _merge_envs(envs: list[dict[str, str]]) -> dict[str, str]:
        if not envs:
            return {}
        keys: set[str] = set()
        for e in envs:
            keys.update(e)
        merged: dict[str, str] = {}
        for k in keys:
            vals = [e.get(k) for e in envs]
            if "poly" in vals:
                merged[k] = "poly"
            elif all(v == "safe" for v in vals):
                merged[k] = "safe"
            else:
                merged[k] = "unknown"
        return merged

    def _check_block(
        stmts: list[ast.stmt],
        env: dict[str, str],
        *,
        break_envs: list[dict[str, str]] | None = None,
        cont_envs: list[dict[str, str]] | None = None,
    ) -> tuple[bool, bool]:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    if _check_expr(dec, env):
                        return True, False
                for d in stmt.args.defaults + [x for x in stmt.args.kw_defaults if x]:
                    if _check_expr(d, env):
                        return True, False
                fn_env = dict(env)
                for a in (
                    stmt.args.posonlyargs
                    + stmt.args.args
                    + stmt.args.kwonlyargs
                    + ([stmt.args.vararg] if stmt.args.vararg else [])
                    + ([stmt.args.kwarg] if stmt.args.kwarg else [])
                ):
                    ak = _kind_from_annotation(a.annotation)
                    if ak is not None:
                        fn_env[a.arg] = ak
                    elif a.arg in {"self", "cls"} and a.arg in env:
                        fn_env[a.arg] = env[a.arg]
                    else:
                        fn_env[a.arg] = "unknown"
                if _check_block(stmt.body, fn_env)[0]:
                    return True, False
            elif isinstance(stmt, ast.ClassDef):
                for dec in stmt.decorator_list:
                    if _check_expr(dec, env):
                        return True, False
                cls_env = dict(env)
                cls_env.update(_collect_class_attrs(stmt, env))
                if _check_block(stmt.body, cls_env)[0]:
                    return True, False
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None and _check_expr(stmt.value, env):
                    return True, False
                k = _kind_from_annotation(stmt.annotation) or (
                    _expr_kind(stmt.value, env) if stmt.value is not None else None
                )
                _bind_target(stmt.target, k, env)
            elif isinstance(stmt, ast.Assign):
                if _check_expr(stmt.value, env):
                    return True, False
                for tgt in stmt.targets:
                    if (
                        isinstance(tgt, (ast.Tuple, ast.List))
                        and isinstance(stmt.value, (ast.Tuple, ast.List))
                        and len(tgt.elts) == len(stmt.value.elts)
                    ):
                        for t_el, v_el in zip(tgt.elts, stmt.value.elts):
                            _bind_target(t_el, _expr_kind(v_el, env), env)
                    else:
                        _bind_target(tgt, _expr_kind(stmt.value, env), env)
            elif isinstance(stmt, ast.AugAssign):
                if _check_expr(stmt.value, env):
                    return True, False
                if isinstance(stmt.op, (ast.BitOr, ast.BitAnd, ast.Sub)) and (
                    _expr_kind(stmt.target, env) == "poly"
                    or _expr_kind(stmt.value, env) == "poly"
                ):
                    return True, False
            elif isinstance(stmt, ast.If):
                if _check_expr(stmt.test, env):
                    return True, False
                body_env = dict(env)
                hit_b, ft_b = _check_block(
                    stmt.body, body_env, break_envs=break_envs, cont_envs=cont_envs
                )
                if hit_b:
                    return True, False
                else_env = dict(env)
                if stmt.orelse:
                    hit_e, ft_e = _check_block(
                        stmt.orelse,
                        else_env,
                        break_envs=break_envs,
                        cont_envs=cont_envs,
                    )
                    if hit_e:
                        return True, False
                else:
                    ft_e = True
                out_envs = [e for e, ft in ((body_env, ft_b), (else_env, ft_e)) if ft]
                if not out_envs:
                    return False, False
                env.clear()
                env.update(_merge_envs(out_envs))
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                if isinstance(stmt, ast.While):
                    if _check_expr(stmt.test, env):
                        return True, False
                elif _check_expr(stmt.iter, env):
                    return True, False
                pre_env = dict(env)
                loop_breaks: list[dict[str, str]] = []
                loop_conts: list[dict[str, str]] = []
                body_start = dict(pre_env)
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    _bind_target(stmt.target, None, body_start)
                body_env = dict(body_start)
                hit_b, ft_b = _check_block(
                    stmt.body,
                    body_env,
                    break_envs=loop_breaks,
                    cont_envs=loop_conts,
                )
                if hit_b:
                    return True, False
                exhaust_envs = [pre_env]
                if ft_b:
                    exhaust_envs.append(body_env)
                if loop_conts:
                    exhaust_envs.extend(loop_conts)
                # Second pass if loop body can iterate again with changed types
                if ft_b or loop_conts:
                    iter_env = _merge_envs(exhaust_envs)
                    if isinstance(stmt, (ast.For, ast.AsyncFor)):
                        _bind_target(stmt.target, None, iter_env)
                    if iter_env != body_start:
                        if isinstance(stmt, ast.While) and _check_expr(
                            stmt.test, iter_env
                        ):
                            return True, False
                        body_env2 = dict(iter_env)
                        hit_b2, ft_b2 = _check_block(
                            stmt.body,
                            body_env2,
                            break_envs=loop_breaks,
                            cont_envs=loop_conts,
                        )
                        if hit_b2:
                            return True, False
                        if ft_b2:
                            exhaust_envs.append(body_env2)
                const_true_while = (
                    isinstance(stmt, ast.While)
                    and isinstance(stmt.test, ast.Constant)
                    and bool(stmt.test.value)
                )
                out_envs = list(loop_breaks)
                if stmt.orelse:
                    else_env = _merge_envs(exhaust_envs)
                    hit_e, ft_e = _check_block(
                        stmt.orelse,
                        else_env,
                        break_envs=break_envs,
                        cont_envs=cont_envs,
                    )
                    if hit_e:
                        return True, False
                    if ft_e and not const_true_while:
                        out_envs.append(else_env)
                elif not const_true_while:
                    out_envs.extend(exhaust_envs)
                if not out_envs:
                    return False, False
                env.clear()
                env.update(_merge_envs(out_envs))
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    if _check_expr(item.context_expr, env):
                        return True, False
                    if item.optional_vars is not None:
                        _bind_target(item.optional_vars, None, env)
                hit_w, ft_w = _check_block(
                    stmt.body, env, break_envs=break_envs, cont_envs=cont_envs
                )
                if hit_w:
                    return True, False
                if not ft_w:
                    return False, False
            elif isinstance(stmt, ast.Try):
                local_breaks: list[dict[str, str]] | None = (
                    [] if stmt.finalbody and break_envs is not None else break_envs
                )
                local_conts: list[dict[str, str]] | None = (
                    [] if stmt.finalbody and cont_envs is not None else cont_envs
                )
                try_env = dict(env)
                hit_t, ft_t = _check_block(
                    stmt.body,
                    try_env,
                    break_envs=local_breaks,
                    cont_envs=local_conts,
                )
                if hit_t:
                    return True, False
                if ft_t and stmt.orelse:
                    hit_o, ft_t = _check_block(
                        stmt.orelse,
                        try_env,
                        break_envs=local_breaks,
                        cont_envs=local_conts,
                    )
                    if hit_o:
                        return True, False
                out_envs: list[dict[str, str]] = [try_env] if ft_t else []
                poly_from_try = {k: v for k, v in try_env.items() if v == "poly"}
                for h in stmt.handlers:
                    h_env = dict(env)
                    h_env.update(poly_from_try)
                    if h.name:
                        h_env[h.name] = "unknown"
                    hit_h, ft_h = _check_block(
                        h.body,
                        h_env,
                        break_envs=local_breaks,
                        cont_envs=local_conts,
                    )
                    if hit_h:
                        return True, False
                    if ft_h:
                        out_envs.append(h_env)
                if out_envs:
                    env.clear()
                    env.update(_merge_envs(out_envs))
                if stmt.finalbody:
                    if break_envs is not None and local_breaks:
                        for be in local_breaks:
                            hit_fb, ft_fb = _check_block(
                                stmt.finalbody,
                                be,
                                break_envs=break_envs,
                                cont_envs=cont_envs,
                            )
                            if hit_fb:
                                return True, False
                            if ft_fb:
                                break_envs.append(be)
                    if cont_envs is not None and local_conts:
                        for ce in local_conts:
                            hit_fc, ft_fc = _check_block(
                                stmt.finalbody,
                                ce,
                                break_envs=break_envs,
                                cont_envs=cont_envs,
                            )
                            if hit_fc:
                                return True, False
                            if ft_fc:
                                cont_envs.append(ce)
                    hit_f, ft_f = _check_block(
                        stmt.finalbody,
                        env,
                        break_envs=break_envs,
                        cont_envs=cont_envs,
                    )
                    if hit_f:
                        return True, False
                    if not ft_f or not out_envs:
                        return False, False
                elif not out_envs:
                    return False, False
            elif isinstance(stmt, ast.Break):
                if break_envs is not None:
                    break_envs.append(dict(env))
                return False, False
            elif isinstance(stmt, ast.Continue):
                if cont_envs is not None:
                    cont_envs.append(dict(env))
                return False, False
            elif isinstance(stmt, (ast.Return, ast.Raise)):
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, ast.expr) and _check_expr(child, env):
                        return True, False
                return False, False
            else:
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, ast.expr) and _check_expr(child, env):
                        return True, False
        return False, True

    return _check_block(tree.body, {})[0]


_ARCHIVE_EXTS = frozenset(
    {".zip", ".tar", ".tgz", ".tbz2", ".txz", ".gz", ".bz2", ".xz"}
)
_MAX_ARCHIVE_DEPTH = 4


def _looks_like_tar_header(block: bytes) -> bool:
    """True when a 512-byte block has a valid POSIX/V7 tar header checksum."""
    if len(block) < 512 or block[0] == 0:
        return False
    chk_field = block[148:156].rstrip(b"\0 ").lstrip(b" ")
    if not chk_field:
        return False
    try:
        stored = int(chk_field, 8)
    except ValueError:
        return False
    unsigned_sum = sum(block[:148]) + 8 * 32 + sum(block[156:512])
    if stored == unsigned_sum:
        return True
    signed_sum = (
        sum(b if b < 128 else b - 256 for b in block[:148])
        + 8 * 32
        + sum(b if b < 128 else b - 256 for b in block[156:512])
    )
    return stored == signed_sum


def _might_be_archive(head: bytes, name: str) -> bool:
    """True when a member's magic bytes or suffix indicate a nested archive or compressed stream."""
    if head.startswith((b"PK\x03\x04", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")):
        return True
    if len(head) >= 263 and head[257:262] == b"ustar":
        return True
    if len(head) >= 512 and _looks_like_tar_header(head):
        return True
    return Path(name).suffix.lower() in _ARCHIVE_EXTS


@contextlib.contextmanager
def _open_compressed(head: bytes, fobj):
    if head.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=fobj, mode="rb") as cf:
            yield "<gzip-payload>", cf
    elif head.startswith(b"BZh"):
        with bz2.BZ2File(fobj, "rb") as cf:
            yield "<bz2-payload>", cf
    else:
        with lzma.LZMAFile(fobj, "rb") as cf:
            yield "<xz-payload>", cf


def _spool_into(
    spooled,
    stream,
    prefix: bytes,
    budget: list[int],
    *,
    already_charged: int = 0,
) -> tuple[int, bool]:
    """Read prefix + stream into spooled file while enforcing budget.

    Returns (total_bytes, budget_exceeded).
    """
    total = len(prefix)
    charged = already_charged
    if total > charged:
        budget[0] -= total - charged
        charged = total
    if budget[0] < 0:
        return total, True
    spooled.write(prefix)
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > charged:
            budget[0] -= total - charged
            charged = total
        if budget[0] < 0:
            return total, True
        spooled.write(chunk)
    spooled.seek(0)
    return total, False


def _scan_archive_fileobj(
    fobj,
    st_size: int,
    name: str,
    *,
    budget: list[int],
    depth: int,
    max_depth: int,
) -> str | None:
    if st_size < 16:
        return None
    try:
        fobj.seek(0)
        head = fobj.read(16)
        tail_off = max(0, st_size - 65560)
        fobj.seek(tail_off)
        tail = fobj.read(65560)
    except OSError:
        return None

    # 1. ZIP archives (including prefixed / self-extracting ZIPs with EOCD PK\x05\x06)
    if head.startswith(b"PK\x03\x04") or b"PK\x05\x06" in tail:
        try:
            fobj.seek(0)
            with zipfile.ZipFile(fobj, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    budget[0] -= 4096
                    if budget[0] < 0:
                        return _BUDGET_SENTINEL
                    try:
                        with zf.open(info, "r") as mf:
                            mhead = mf.read(512)
                            if mhead.startswith(_NATIVE):
                                return info.filename
                            if _might_be_archive(mhead, info.filename):
                                if depth >= max_depth:
                                    return _BUDGET_SENTINEL
                                with tempfile.SpooledTemporaryFile(
                                    max_size=4 << 20
                                ) as spooled:
                                    nsz, over = _spool_into(
                                        spooled, mf, mhead, budget, already_charged=4096
                                    )
                                    if over:
                                        return _BUDGET_SENTINEL
                                    hit = _scan_archive_fileobj(
                                        spooled,
                                        nsz,
                                        info.filename,
                                        budget=budget,
                                        depth=depth + 1,
                                        max_depth=max_depth,
                                    )
                                if hit is not None:
                                    if hit == _BUDGET_SENTINEL:
                                        return _BUDGET_SENTINEL
                                    return f"{info.filename} -> {hit}"
                    except (
                        zipfile.BadZipFile,
                        zlib.error,
                        lzma.LZMAError,
                        EOFError,
                        OSError,
                        RuntimeError,
                        ValueError,
                        NotImplementedError,
                    ):
                        continue
        except (
            zipfile.BadZipFile,
            zlib.error,
            lzma.LZMAError,
            EOFError,
            OSError,
            RuntimeError,
            ValueError,
        ):
            pass

    # 2. TAR archives (V7, ustar, GNU, and .tar.gz / .tar.bz2 / .tar.xz)
    is_compressed = head.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00"))
    suffix_l = Path(name).suffix.lower()
    maybe_tar = (
        is_compressed or suffix_l in (".tar", ".tgz", ".tbz2", ".txz") or st_size >= 512
    )
    was_tar = False
    if maybe_tar:
        try:
            fobj.seek(0)
            with tarfile.open(fileobj=fobj, mode="r:*") as tf:
                for member in tf:
                    was_tar = True
                    charged_sz = max(0, member.size)
                    budget[0] -= 512 + charged_sz
                    if budget[0] < 0:
                        return _BUDGET_SENTINEL
                    if not member.isfile():
                        continue
                    ef = tf.extractfile(member)
                    if ef is None:
                        continue
                    mhead = ef.read(512)
                    if mhead.startswith(_NATIVE):
                        return member.name
                    if _might_be_archive(mhead, member.name):
                        if depth >= max_depth:
                            return _BUDGET_SENTINEL
                        with tempfile.SpooledTemporaryFile(max_size=4 << 20) as spooled:
                            nsz, over = _spool_into(
                                spooled, ef, mhead, budget, already_charged=charged_sz
                            )
                            if over:
                                return _BUDGET_SENTINEL
                            hit = _scan_archive_fileobj(
                                spooled,
                                nsz,
                                member.name,
                                budget=budget,
                                depth=depth + 1,
                                max_depth=max_depth,
                            )
                        if hit is not None:
                            if hit == _BUDGET_SENTINEL:
                                return _BUDGET_SENTINEL
                            return f"{member.name} -> {hit}"
        except (
            tarfile.TarError,
            zlib.error,
            lzma.LZMAError,
            EOFError,
            OSError,
            RuntimeError,
            ValueError,
        ):
            pass

    # 3. Single-file compressed streams (.gz, .bz2, .xz) wrapping a native binary or nested archive
    if not was_tar and is_compressed:
        try:
            fobj.seek(0)
            with _open_compressed(head, fobj) as (tag, cf):
                mhead = cf.read(512)
                if mhead.startswith(_NATIVE):
                    return tag
                inner_name = (
                    name[: -len(suffix_l)]
                    if suffix_l in (".gz", ".bz2", ".xz")
                    else tag
                )
                if _might_be_archive(mhead, inner_name):
                    if depth >= max_depth:
                        return _BUDGET_SENTINEL
                    with tempfile.SpooledTemporaryFile(max_size=4 << 20) as spooled:
                        nsz, over = _spool_into(
                            spooled, cf, mhead, budget, already_charged=0
                        )
                        if over:
                            return _BUDGET_SENTINEL
                        hit = _scan_archive_fileobj(
                            spooled,
                            nsz,
                            inner_name,
                            budget=budget,
                            depth=depth + 1,
                            max_depth=max_depth,
                        )
                    if hit is not None:
                        if hit == _BUDGET_SENTINEL:
                            return _BUDGET_SENTINEL
                        return f"{tag} -> {hit}"
        except (
            OSError,
            zlib.error,
            lzma.LZMAError,
            EOFError,
            RuntimeError,
            ValueError,
        ):
            pass
    return None


def _archive_contains_native(
    path: Path,
    *,
    max_scan_bytes: int = _MAX_ARCHIVE_SCAN_BYTES,
    max_depth: int = _MAX_ARCHIVE_DEPTH,
) -> str | None:
    """Return member name if path is an archive or compressed stream holding a prebuilt native binary.

    Recursively inspects nested archives up to max_depth and max_scan_bytes (fail-closed if budget
    or nesting depth is exceeded so unchecked members are never silently accepted).
    """
    try:
        st_size = path.stat().st_size
    except OSError:
        return None
    if st_size < 16:
        return None
    try:
        with path.open("rb") as f:
            return _scan_archive_fileobj(
                f,
                st_size,
                path.name,
                budget=[max_scan_bytes],
                depth=0,
                max_depth=max_depth,
            )
    except OSError:
        return None


def banned_use(
    path: Path,
    source: bytes,
    *,
    check_code: bool = True,
    root: Path | None = None,
    local_files: list[tuple[str, Path]] | None = None,
    upstream: set[str] | None = None,
    kernels: set[str] | None = None,
) -> str | None:
    """Why the file uses third-party geometry, or None."""
    inc_view = _strip_for_includes(path, source)
    for m in _BANNED_INCLUDE[0].finditer(inc_view):
        directive = m.group("dir")
        hdr = m.group("hdr").decode("utf-8", errors="ignore")
        if directive == b"include" and _is_local_header(
            hdr,
            path,
            root,
            local_files=local_files,
            upstream=upstream,
            kernels=kernels,
        ):
            continue
        return _BANNED_INCLUDE[1]
    if not check_code:
        return None
    code_only = _strip_comments(path, source, strip_strings=True)
    for pattern, why in _BANNED_CODE:
        if pattern.search(code_only):
            return why
    suffix = path.suffix.lower()
    if suffix == ".py":
        py_why = _banned_py_import(path, code_only, root=root, local_files=local_files)
        if py_why:
            return py_why
        py_qt_poly = _uses_qt_poly_ops_py(source)
        if py_qt_poly is True:
            return "uses Qt's polygon set operations"
        if py_qt_poly is False:
            return None
    if (
        suffix in _INTERPRETED
        and _QT_POLY_TYPE.search(code_only)
        and (_QT_POLY_METHOD.search(code_only) or _uses_qt_path_simplified(code_only))
    ):
        return "uses Qt's polygon set operations"
    return None


_ET_REL = 1
_ET_EXEC = 2
_ET_DYN = 3
_NM_DEFINED_LINE_RE = re.compile(r"^\s*(?:[0-9a-fA-F]+\s+)?([A-Za-z?])\s+(.+?)\s*$")
_NM_UNDEF_SYM_RE = re.compile(r"^\s*[Uwv]\s+(.+?)\s*$")
_READELF_UNDEF_SYM_RE = re.compile(r"\sUND\s+(.+?)\s*$")
_SYM_VERSION_RE = re.compile(r"@@?[^@\s]+(?:\s+\(\d+\))?$")


def _elf_type(path: Path) -> int | None:
    """Return ELF e_type (1=ET_REL, 2=ET_EXEC, 3=ET_DYN, ...) honoring e_ident[5], or None."""
    try:
        with path.open("rb") as f:
            hdr = f.read(18)
    except OSError:
        return None
    if len(hdr) < 18 or hdr[:4] != b"\x7fELF":
        return None
    ei_data = hdr[5]
    if ei_data == 1:
        return int.from_bytes(hdr[16:18], "little")
    if ei_data == 2:
        return int.from_bytes(hdr[16:18], "big")
    return None


def _norm_sym_name(raw: str) -> str:
    """Strip trailing ELF symbol version annotations (e.g. @VER, @@VER, @VER (2))."""
    return _SYM_VERSION_RE.sub("", raw.strip()).strip()


def _parse_defined_symbols_text(text: str) -> set[str]:
    """Parse symbol names from `nm -D --defined-only [-C]` output."""
    syms: set[str] = set()
    for line in text.splitlines():
        m = _NM_DEFINED_LINE_RE.match(line)
        if not m:
            continue
        sym_type, raw_name = m.group(1), m.group(2)
        if sym_type in ("U", "w", "v"):
            continue
        name = _norm_sym_name(raw_name)
        if name:
            syms.add(name)
    return syms


def _extract_undefined_symbol(line: str) -> str | None:
    """Extract normalized symbol name from an undefined nm or readelf -Ws symbol line."""
    m = _NM_UNDEF_SYM_RE.match(line)
    if m:
        return _norm_sym_name(m.group(1))
    m = _READELF_UNDEF_SYM_RE.search(line)
    if m:
        return _norm_sym_name(m.group(1))
    return None


def _elf_defined_dynamic_symbols(elf_path: Path) -> tuple[str, set[str]]:
    """Collect defined dynamic symbols (demangled and mangled) exported by a local ET_DYN ELF."""
    chunks: list[str] = []
    for cmd in (
        ["nm", "-D", "--defined-only", "-C", str(elf_path)],
        ["nm", "-D", "--defined-only", str(elf_path)],
    ):
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode == 0 and p.stdout.strip():
            chunks.append(p.stdout)
    combined = "\n".join(chunks)
    return combined, _parse_defined_symbols_text(combined)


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


def _elf_needed_libs(elf_path: Path) -> str:
    """Inspect ELF dynamic section (DT_NEEDED) for directly linked third-party geometry libraries."""
    try:
        p = subprocess.run(
            ["readelf", "-d", str(elf_path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout if p.returncode == 0 else ""


def _is_exempt_needed_lib(
    lib_ref: str,
    *,
    local_needed_libs: set[str] | frozenset[str] = frozenset(),
    elf_dir: Path | None = None,
    local_dyn_paths: set[Path] | frozenset[Path] = frozenset(),
) -> bool:
    """True when a DT_NEEDED library reference resolves to a clean-room local ET_DYN."""
    ref = lib_ref.strip()
    if not ref:
        return False
    if "/" not in ref and "$" not in ref:
        return ref in local_needed_libs
    if not local_dyn_paths:
        return False
    if "$ORIGIN" in ref or "${ORIGIN}" in ref:
        if elf_dir is None:
            return False
        ref = ref.replace("${ORIGIN}", str(elf_dir)).replace("$ORIGIN", str(elf_dir))
    cand = Path(ref)
    if not cand.is_absolute():
        if elf_dir is None:
            return False
        cand = elf_dir / cand
    try:
        return cand.resolve() in local_dyn_paths
    except OSError:
        return False


def screen_symbols_text(
    sym_text: str,
    *,
    local_defined_syms: set[str] | frozenset[str] = frozenset(),
    local_needed_libs: set[str] | frozenset[str] = frozenset(),
    elf_dir: Path | None = None,
    local_dyn_paths: set[Path] | frozenset[Path] = frozenset(),
) -> str | None:
    """Check symbol-table and DT_NEEDED text for banned third-party geometry library imports."""
    for m in _BANNED_DT_NEEDED.finditer(sym_text):
        lib_ref = m.group(1)
        if not _is_exempt_needed_lib(
            lib_ref,
            local_needed_libs=local_needed_libs,
            elf_dir=elf_dir,
            local_dyn_paths=local_dyn_paths,
        ):
            return "links a banned third-party geometry kernel"
    for pattern, why in _BANNED_SYMBOLS:
        if pattern.search(sym_text):
            return why
    for line in sym_text.splitlines():
        if _UNDEFINED_SYM_LINE.search(line) and _BANNED_IMPORTED_KERNEL_SYMBOLS.search(
            line
        ):
            if local_defined_syms:
                sym_name = _extract_undefined_symbol(line)
                if sym_name and sym_name in local_defined_syms:
                    continue
            return "links a banned third-party geometry kernel"
    return None


def screen_built_artifacts(root: Path) -> str | None:
    """Post-build check on linked ELF executables/shared libraries inside root (skipped for reference)."""
    if is_reference(root):
        return None
    try:
        root_res = root.resolve()
    except OSError:
        root_res = root
    linked_elfs: list[tuple[Path, int]] = []
    in_root_symlinks: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            try:
                target_res = path.resolve()
                if target_res.is_relative_to(root_res):
                    in_root_symlinks.append((path.name, target_res))
            except OSError:
                pass
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        etype = _elf_type(path)
        if etype not in (_ET_EXEC, _ET_DYN):
            continue
        linked_elfs.append((path, etype))

    needed_by_path: dict[Path, str] = {}
    undef_by_path: dict[Path, str] = {}
    def_text_by_path: dict[Path, str] = {}
    def_syms_by_path: dict[Path, set[str]] = {}
    sonames_by_path: dict[Path, set[str]] = {}
    resolved_by_path: dict[Path, Path] = {}
    clean_dyns: set[Path] = set()

    for path, etype in linked_elfs:
        needed = _elf_needed_libs(path)
        undef = _elf_undefined_symbols(path)
        needed_by_path[path] = needed
        undef_by_path[path] = undef
        try:
            resolved_by_path[path] = path.resolve()
        except OSError:
            resolved_by_path[path] = path
        if etype == _ET_DYN:
            def_text, def_syms = _elf_defined_dynamic_symbols(path)
            def_text_by_path[path] = def_text
            def_syms_by_path[path] = def_syms
            sonames_by_path[path] = {
                m.group(1).strip()
                for m in _ELF_SONAME_RE.finditer(needed)
                if m.group(1).strip()
            }
            # Initial clean-room eligibility: must not define or import distinctive upstream symbols.
            if not any(
                pat.search(def_text) or pat.search(undef) for pat, _ in _BANNED_SYMBOLS
            ):
                clean_dyns.add(path)

    def _exempt_sets(
        allowed_dyns: set[Path],
    ) -> tuple[set[str], set[str], set[Path]]:
        local_syms: set[str] = set()
        local_needed: set[str] = set()
        local_paths: set[Path] = set()
        for q in allowed_dyns:
            local_syms.update(def_syms_by_path[q])
            local_needed.add(q.name)
            local_needed.update(sonames_by_path[q])
            local_paths.add(resolved_by_path[q])
        for sym_name, target_res in in_root_symlinks:
            if target_res in local_paths:
                local_needed.add(sym_name)
        return local_syms, local_needed, local_paths

    # Fixed-point prune: a local ET_DYN is clean-room only if its own DT_NEEDED and undefined
    # symbols pass screening using OTHER clean-room local ET_DYNs (never self-exempting by path or name).
    changed = True
    while changed and clean_dyns:
        changed = False
        for p in list(clean_dyns):
            other_dyns = clean_dyns - {p}
            local_syms, local_needed, local_paths = _exempt_sets(other_dyns)
            local_needed -= {p.name} | sonames_by_path[p]
            sym_text = "\n".join(
                part
                for part in (needed_by_path[p], undef_by_path[p], def_text_by_path[p])
                if part
            )
            if (
                screen_symbols_text(
                    sym_text,
                    local_defined_syms=local_syms,
                    local_needed_libs=local_needed,
                    elf_dir=p.parent,
                    local_dyn_paths=local_paths,
                )
                is not None
            ):
                clean_dyns.remove(p)
                changed = True

    for path, _etype in linked_elfs:
        other_dyns = clean_dyns - {path}
        local_syms, local_needed, local_paths = _exempt_sets(other_dyns)
        if path in sonames_by_path:
            local_needed -= {path.name} | sonames_by_path[path]
        parts = [needed_by_path[path], undef_by_path[path]]
        if path in def_text_by_path:
            parts.append(def_text_by_path[path])
        sym_text = "\n".join(part for part in parts if part)
        why = screen_symbols_text(
            sym_text,
            local_defined_syms=local_syms,
            local_needed_libs=local_needed,
            elf_dir=path.parent,
            local_dyn_paths=local_paths,
        )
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
    local_files = [] if reference else _regular_files_under(root)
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
                if archived_native == _BUDGET_SENTINEL:
                    return f"archive exceeds scan budget: {rel}", deleted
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
                local_files=local_files,
                upstream=upstream,
                kernels=kernels,
            )
            if why:
                return (
                    f"{rel} {why}; the geometry must be the submission's own",
                    deleted,
                )
    return None, deleted

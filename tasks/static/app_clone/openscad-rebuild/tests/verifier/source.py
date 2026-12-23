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
    r"\(NEEDED\)\s+Shared library:\s*\[[^\]]*lib(?:CGAL|manifold|Clipper2|clipper2|polyclipping|tess2)\b[^\]]*\]"
)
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


def _is_local_py_module(
    mod_name: str,
    path: Path,
    root: Path | None,
    *,
    local_files: list[tuple[str, Path]] | None = None,
) -> bool:
    """True when mod_name resolves to a local regular .py module, package, or PEP-420 namespace package."""
    if root is not None and root.is_dir():
        try:
            root_res = root.resolve()
        except OSError:
            return False
        mod_file = f"{mod_name}.py"
        files = local_files if local_files is not None else _regular_files_under(root)
        for rel_posix, p in files:
            parts = rel_posix.split("/")
            is_mod_file = parts[-1] == mod_file
            # Matches both regular packages (<mod>/__init__.py) and PEP-420 namespace packages
            # (<root>/.../<mod>/.../*.py without __init__.py).
            is_pkg_file = parts[-1].endswith(".py") and mod_name in parts[:-1]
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
        for cand in (
            path.parent / f"{mod_name}.py",
            path.parent / mod_name / "__init__.py",
        ):
            try:
                if stat.S_ISREG(cand.lstat().st_mode):
                    return True
            except OSError:
                continue
        ns_dir = path.parent / mod_name
        try:
            if not ns_dir.is_symlink() and ns_dir.is_dir():
                for cand in ns_dir.rglob("*.py"):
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


def _archive_contains_native(
    path: Path, *, max_scan_bytes: int = _MAX_ARCHIVE_SCAN_BYTES
) -> str | None:
    """Return member name if path is an archive or compressed stream holding a prebuilt native binary.

    Scans all archive members up to max_scan_bytes (fail-closed if budget is exceeded so unchecked
    members are never silently accepted) and handles corrupt compressed streams gracefully.
    """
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
                scanned = 0
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    scanned += 4096
                    if scanned > max_scan_bytes:
                        return _BUDGET_SENTINEL
                    try:
                        with zf.open(info, "r") as mf:
                            if mf.read(8).startswith(_NATIVE):
                                return info.filename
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
    suffix_l = path.suffix.lower()
    maybe_tar = (
        is_compressed or suffix_l in (".tar", ".tgz", ".tbz2", ".txz") or st_size >= 512
    )
    if maybe_tar:
        try:
            with tarfile.open(path, "r:*") as tf:
                scanned = 0
                for member in tf:
                    scanned += 512 + max(0, member.size)
                    if scanned > max_scan_bytes:
                        return _BUDGET_SENTINEL
                    if not member.isfile():
                        continue
                    ef = tf.extractfile(member)
                    if ef is not None and ef.read(8).startswith(_NATIVE):
                        return member.name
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

    # 3. Single-file compressed streams (.gz, .bz2, .xz) wrapping a native binary directly
    if head.startswith(b"\x1f\x8b"):
        try:
            with gzip.open(path, "rb") as gf:
                if gf.read(8).startswith(_NATIVE):
                    return "<gzip-payload>"
        except (OSError, zlib.error, EOFError, RuntimeError, ValueError):
            pass
    elif head.startswith(b"BZh"):
        try:
            with bz2.open(path, "rb") as bf:
                if bf.read(8).startswith(_NATIVE):
                    return "<bz2-payload>"
        except (OSError, EOFError, RuntimeError, ValueError):
            pass
    elif head.startswith(b"\xfd7zXZ\x00"):
        try:
            with lzma.open(path, "rb") as xf:
                if xf.read(8).startswith(_NATIVE):
                    return "<xz-payload>"
        except (OSError, lzma.LZMAError, EOFError, RuntimeError, ValueError):
            pass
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
    if path.suffix.lower() == ".py":
        py_why = _banned_py_import(path, code_only, root=root, local_files=local_files)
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


def screen_symbols_text(sym_text: str) -> str | None:
    """Check symbol-table and DT_NEEDED text for banned third-party geometry library imports."""
    if _BANNED_DT_NEEDED.search(sym_text):
        return "links a banned third-party geometry kernel"
    for pattern, why in _BANNED_SYMBOLS:
        if pattern.search(sym_text):
            return why
    for line in sym_text.splitlines():
        if _UNDEFINED_SYM_LINE.search(line) and _BANNED_IMPORTED_KERNEL_SYMBOLS.search(
            line
        ):
            return "links a banned third-party geometry kernel"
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
        sym_text = "\n".join(
            part
            for part in (_elf_needed_libs(path), _elf_undefined_symbols(path))
            if part
        )
        why = screen_symbols_text(sym_text)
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

"""Screen the delivered source before compile.sh runs.

- Native build products (ELF files, static archives, LLVM bitcode, WebAssembly) are deleted, so
  the program is built from what was delivered, never handed in prebuilt.
- A C/C++ file whose token stream (comments and spacing aside) is that of one of OpenSCAD's own
  implementation files rejects the build. upstream.sha256 holds those fingerprints, of
  OpenSCAD's src/ at the pinned commit (src/ext, the vendored third-party code, left out).
- The geometry must be the submission's own. A C/C++ file with the token stream of a file of
  the geometry kernels OpenSCAD builds on (kernels.sha256: CGAL 6.0.1, Manifold and Clipper2 at
  OpenSCAD's submodule commits, OpenSCAD's copies of CGAL extensions and libtess2) rejects the
  build, and so does source that includes those libraries or Boost.Geometry / Boost.Polygon or
  calls GLU's tessellator.
- The reference solution is OpenSCAD's own source. It carries a key made for this task; only the
  key's digest is here, so a submission cannot claim it.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import stat
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
_KERNELS = Path(__file__).with_name("kernels.sha256")
# Third-party geometry the submission may not use, by unambiguous names only (a false match
# rejects the whole build): the libraries' own include paths and GLU's tessellator.
_BANNED_INCLUDE = (
    re.compile(rb'#\s*include\s*[<"](?:CGAL/|boost/(?:geometry|polygon)[/.]|'
               rb'manifold/(?:manifold|cross_section|polygon|common|linalg|meshIO|vec_view)\.h|'
               rb'clipper2/clipper(?:\.(?:core|engine|offset|minkowski|rectclip|export|version))?\.h)'),
    "includes a third-party geometry library",
)
_BANNED_CODE = [
    (re.compile(rb'\bgluNewTess\b|\bgluTess(?:BeginPolygon|Vertex|Callback|Property)\b'), "uses GLU's tessellator"),
    (re.compile(rb'\bQ(?:PainterPath|PolygonF?)::(?:united|intersected|subtracted)\b'),
     "uses Qt's polygon set operations"),
]
_CPP = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".inl", ".l", ".y"}
_HASH_COMMENT = {".py", ".cmake"}
_SCAN = _CPP | {".rs", ".py", ".cmake", ".go", ".zig", ".d", ".java", ".js", ".ts"}
_TOKENS = re.compile(rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]', re.DOTALL)
_C_COMMENTS = re.compile(rb'(?P<str>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|//[^\n]*|/\*.*?\*/', re.DOTALL)
_HASH_COMMENTS = re.compile(rb'(?P<str>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|#[^\n]*')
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
        return b" "
    return pat.sub(repl, source)


def banned_use(path: Path, source: bytes) -> str | None:
    """Why the file uses third-party geometry, or None."""
    no_comments = _strip_comments(path, source, strip_strings=False)
    if _BANNED_INCLUDE[0].search(no_comments):
        return _BANNED_INCLUDE[1]
    code_only = _strip_comments(path, source, strip_strings=True)
    for pattern, why in _BANNED_CODE:
        if pattern.search(code_only):
            return why
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete native build products and screen the source. Returns (rejection or None, deleted)."""
    reference = is_reference(root)
    upstream = set() if reference else set(_FINGERPRINTS.read_text().split())
    kernels = set() if reference or not _KERNELS.is_file() else set(_KERNELS.read_text().split())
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
                continue
            suffix = path.suffix.lower()
            if reference or suffix not in _SCAN:
                continue
            source = head + f.read()
            if suffix in _CPP:
                fp = fingerprint(source)
                if fp in upstream:
                    return f"source matches an upstream OpenSCAD implementation file: {rel}", deleted
                if fp in kernels:
                    return f"source matches a file of a third-party geometry kernel: {rel}", deleted
            why = banned_use(path, source)
            if why:
                return f"{rel} {why}; the geometry must be the submission's own", deleted
    return None, deleted

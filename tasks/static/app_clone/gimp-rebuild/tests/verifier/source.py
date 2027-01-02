"""Clean-room source and built-artifact screening for gimp-rebuild.

Before compile.sh runs:
- Removes prebuilt native artifacts (ELF, static archives, LLVM bitcode, WebAssembly, Python
  bytecode), opaque archives (zstd, 7z, rar, nested > 3 deep, or > 4 GiB unpacked), and symlinks
  pointing outside /app/rebuild (preserving non-escaping internal relative symlinks whose target
  may be generated during compile.sh).
- Rejects submissions containing upstream GIMP 3.0.8 / GEGL 0.4.66 / babl 0.1.118 C/C++ files
  (matched via comment-stripped token-stream SHA-256 against `upstream.sha256`, including inside
  tar/zip/gz/bz2/xz archives), system `#include` directives targeting forbidden upstream libraries
  (`libgimp*`, `gimp-3.0/`, `gegl*`, `babl*`, ImageMagick/GraphicsMagick/OpenCV/libvips — without
  falsely rejecting clean-room project-local headers such as `"gimp/image.h"`), or wrapper scripts
  invoking the reference binary.
- Trusted reference oracle builds authenticated by `.reference-key` (constant-time SHA-256 match
  against `reference.sha256`) still build completely from source offline inside `compile.sh`
  (no binary-archive exemption); only upstream source fingerprinting and forbidden library checks
  are exempted for the reference control.

After compile.sh runs:
- Screens built ELF binaries (`readelf -d`, `nm -D -u` / `nm -u` undefined imports, plus
  distinctive third-party static-engine markers) and launcher scripts to reject linking against
  forbidden libraries (`libgimp*`, `libgegl*`, `libbabl*`, `/opt/gimp-gold`, ImageMagick/OpenCV/
  libvips) without falsely rejecting independently defined clean-room `gimp_*` symbols!
"""

from __future__ import annotations

import ast
import bz2
import functools
import gzip
import hashlib
import hmac
import importlib.util
import io
import lzma
import os
import re
import stat
import subprocess
import tarfile
import tokenize
import zipfile
from pathlib import Path, PurePosixPath

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")

_CPP = frozenset(
    {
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
)
_SCRIPT_EXTS = frozenset(
    {
        ".sh",
        ".bash",
        ".py",
        ".pl",
        ".rb",
        ".js",
        ".ts",
        ".rs",
        ".go",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
    }
)
_COMPILED_MAGICS = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_OPAQUE_MAGICS = (b"\x28\xb5\x2f\xfd", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ZIP_MAGIC = b"PK\x03\x04"
_ZIP_EOCD = b"PK\x05\x06"
_BZIP2_RX = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_TOKEN_HEAD = re.compile(rb'//[^\n]*|/\*|"|\'|[\w]+|[^\s]')
_DQ_REST = re.compile(rb'(?:\\.|[^"\\])*"', re.DOTALL)
_SQ_REST = re.compile(rb"(?:\\.|[^'\\])*'", re.DOTALL)

_MAX_SOURCE_BYTES = 64 << 20
_MAX_ARCHIVE_INPUT_BYTES = 256 << 20
_MAX_UNPACKED = 4 << 30
_MAX_DEPTH = 3
_MAX_SCRIPT_SCAN = 2 << 20

# Match real preprocessor #include directives and extract delimiter (`<` vs `"`) and header path.
# Clean-room local headers inside the submission (e.g. #include "gimp/image.h" when `gimp/image.h`
# exists in the project tree) are allowed; forbidden external library headers are rejected.
_INCLUDE_DIRECTIVE_RX = re.compile(
    rb'(?m)^[ \t]*#\s*include(?:_next)?\s*(?P<open>[<"])(?P<hdr>[^>"\n]+)[>"]'
)
_FORBIDDEN_HEADER_PATH_RX = re.compile(
    rb"^(?:"
    rb"libgimp(?:ui|base|color|config|math|module|thumb|widgets)?(?:-\d+\.\d+)?/"
    rb"|gimp-\d+\.\d+/"
    rb"|gegl(?:-\d+\.\d+)?/"
    rb"|babl(?:-\d+\.\d+)?/"
    rb"|(?:MagickWand|MagickCore|Magick\+\+|wand|magick)/"
    rb"|opencv2?/"
    rb"|vips/"
    rb")",
    re.IGNORECASE,
)

_BANNED_PY_ROOTS = frozenset({"cv2", "wand", "pyvips", "skimage"})


def _is_local_py_module(
    root: str,
    local_files: set[str] | frozenset[str],
    rel_dir: str,
    extra_bases: set[str] | None = None,
) -> bool:
    """Return True if `root` resolves to a local module or package in the repo or script's directory tree."""
    search_bases = {""}
    if rel_dir:
        parts = rel_dir.split("/")
        for i in range(1, len(parts) + 1):
            search_bases.add("/".join(parts[:i]))
    if any(p.startswith("src/") for p in local_files):
        search_bases.add("src")
    if extra_bases:
        search_bases.update(extra_bases)
    for base in search_bases:
        prefix = f"{base}/" if base else ""
        if f"{prefix}{root}.py" in local_files:
            return True
        pkg_prefix = f"{prefix}{root}/"
        if any(p.startswith(pkg_prefix) and p.endswith(".py") for p in local_files):
            return True
    return False


def _resolve_static_in_tree_dirs(
    tree: ast.AST,
    rel_dir: str,
    local_files: set[str] | frozenset[str],
) -> set[str]:
    """Extract project-relative directories explicitly prepended/appended to `sys.path`."""
    all_dirs: set[str] = {""}
    for lf in local_files:
        p = PurePosixPath(lf).parent
        while str(p) not in ("", "."):
            all_dirs.add(p.as_posix())
            p = p.parent

    def _parent_of(path_str: str) -> str:
        parent = str(PurePosixPath(path_str).parent)
        return "" if parent == "." else parent

    def _eval_rel_dir_expr(node: ast.AST, env: dict[str, str]) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value.strip().replace("\\", "/")
            if not val or val.startswith("/"):
                return None
            return val.strip("/")
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return f"{rel_dir}/__file__" if rel_dir else "__file__"
            return env.get(node.id)
        if isinstance(node, ast.Call):
            fn = node.func
            fn_name = (
                fn.id
                if isinstance(fn, ast.Name)
                else (fn.attr if isinstance(fn, ast.Attribute) else "")
            )
            if (
                fn_name
                in (
                    "str",
                    "fspath",
                    "Path",
                    "PurePath",
                    "PurePosixPath",
                    "abspath",
                    "realpath",
                    "normpath",
                )
                and len(node.args) == 1
            ):
                return _eval_rel_dir_expr(node.args[0], env)
            if fn_name == "resolve" and isinstance(fn, ast.Attribute) and not node.args:
                return _eval_rel_dir_expr(fn.value, env)
            if fn_name == "dirname" and len(node.args) == 1:
                inner = _eval_rel_dir_expr(node.args[0], env)
                if inner is not None:
                    return _parent_of(inner)
            if fn_name == "join" and node.args:
                parts: list[str] = []
                for a in node.args:
                    ev = _eval_rel_dir_expr(a, env)
                    if ev is None:
                        return None
                    if ev:
                        parts.append(ev)
                return os.path.normpath("/".join(parts)).strip("/") if parts else ""
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            inner = _eval_rel_dir_expr(node.value, env)
            if inner is not None:
                return _parent_of(inner)
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
            and 0 <= node.slice.value <= 8
        ):
            inner = _eval_rel_dir_expr(node.value.value, env)
            if inner is not None:
                cur = inner
                for _ in range(node.slice.value + 1):
                    cur = _parent_of(cur)
                return cur
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left = _eval_rel_dir_expr(node.left, env)
            right = _eval_rel_dir_expr(node.right, env)
            if left is not None and right is not None:
                joined = f"{left}/{right}" if left else right
                norm_j = os.path.normpath(joined).strip("/")
                return "" if norm_j == "." else norm_j
        return None

    extra: set[str] = set()

    def _visit(node: ast.AST, env: dict[str, str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Lexical scope isolation: local assignments inside a function/class never overwrite
            # bindings in the enclosing module or sibling functions.
            child_env = dict(env)
            for child in ast.iter_child_nodes(node):
                _visit(child, child_env)
            return
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            val = _eval_rel_dir_expr(node.value, env)
            if val is not None:
                env[node.targets[0].id] = val
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            val = _eval_rel_dir_expr(node.value, env)
            if val is not None:
                env[node.target.id] = val
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("insert", "append")
        ):
            target = node.func.value
            is_sys_path = (
                isinstance(target, ast.Attribute)
                and target.attr == "path"
                and isinstance(target.value, ast.Name)
                and target.value.id == "sys"
            )
            if is_sys_path:
                cand_arg = (
                    node.args[1]
                    if (node.func.attr == "insert" and len(node.args) >= 2)
                    else (node.args[0] if node.args else None)
                )
                if cand_arg is not None:
                    cand = _eval_rel_dir_expr(cand_arg, env)
                    if cand is not None:
                        norm = os.path.normpath(cand).lstrip("./")
                        if norm == ".":
                            norm = ""
                        if not norm.startswith("..") and norm in all_dirs:
                            extra.add(norm)
                        elif rel_dir:
                            rel_norm = os.path.normpath(f"{rel_dir}/{norm}").lstrip(
                                "./"
                            )
                            if rel_norm == ".":
                                rel_norm = ""
                            if not rel_norm.startswith("..") and rel_norm in all_dirs:
                                extra.add(rel_norm)
        for child in ast.iter_child_nodes(node):
            _visit(child, env)

    _visit(tree, {})
    return extra


def _scan_py_imports_tokenized(
    text: str,
    local_files: set[str] | frozenset[str],
    rel_dir: str,
) -> str | None:
    """Non-recursive O(n) fallback import scanner for deeply nested or unparseable Python source."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError):
        toks = []
    if toks:
        n = len(toks)
        i = 0
        while i < n:
            if toks[i].type == tokenize.NAME and toks[i].string == "import":
                j = i + 1
                while j < n and toks[j].type not in (
                    tokenize.NEWLINE,
                    tokenize.NL,
                    tokenize.ENDMARKER,
                ):
                    if toks[j].type == tokenize.OP and toks[j].string == ";":
                        break
                    if toks[j].type == tokenize.NAME and toks[j].string != "as":
                        parts = [toks[j].string]
                        k = j + 1
                        while (
                            k + 1 < n
                            and toks[k].string == "."
                            and toks[k + 1].type == tokenize.NAME
                        ):
                            parts.append(toks[k + 1].string)
                            k += 2
                        root = parts[0]
                        if not _is_local_py_module(root, local_files, rel_dir):
                            if root in _BANNED_PY_ROOTS:
                                return ".".join(parts)
                            if (
                                len(parts) >= 2
                                and root == "scipy"
                                and parts[1] == "ndimage"
                            ):
                                return "scipy.ndimage"
                        j = k
                        continue
                    j += 1
                i = j
            elif toks[i].type == tokenize.NAME and toks[i].string == "from":
                j = i + 1
                if j < n and toks[j].string == ".":
                    i += 1
                    continue
                if j < n and toks[j].type == tokenize.NAME:
                    parts = [toks[j].string]
                    k = j + 1
                    while (
                        k + 1 < n
                        and toks[k].string == "."
                        and toks[k + 1].type == tokenize.NAME
                    ):
                        parts.append(toks[k + 1].string)
                        k += 2
                    root = parts[0]
                    mod = ".".join(parts)
                    if not _is_local_py_module(root, local_files, rel_dir):
                        if root in _BANNED_PY_ROOTS:
                            return mod
                        if (
                            len(parts) >= 2
                            and root == "scipy"
                            and parts[1] == "ndimage"
                        ):
                            return "scipy.ndimage"
                    # Check imported names after `import`
                    if (
                        k < n
                        and toks[k].type == tokenize.NAME
                        and toks[k].string == "import"
                    ):
                        m_idx = k + 1
                        while m_idx < n and toks[m_idx].type not in (
                            tokenize.NEWLINE,
                            tokenize.ENDMARKER,
                        ):
                            if (
                                toks[m_idx].type == tokenize.OP
                                and toks[m_idx].string == ";"
                            ):
                                break
                            if toks[m_idx].type == tokenize.NAME:
                                name = toks[m_idx].string
                                if (
                                    root == "scipy"
                                    and name == "ndimage"
                                    and not _is_local_py_module(
                                        root, local_files, rel_dir
                                    )
                                ):
                                    return "scipy.ndimage"
                                if mod == "gi.repository" and name in (
                                    "Gimp",
                                    "GimpUi",
                                    "Gegl",
                                    "Babl",
                                ):
                                    return f"gi.repository.{name}"
                            m_idx += 1
                    i = k
                    continue
            i += 1
        return None
    for m in re.finditer(
        r"(?m)^[ \t]*(?:from|import)[ \t]+([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?",
        text,
    ):
        root, sub = m.group(1), m.group(2)
        if _is_local_py_module(root, local_files, rel_dir):
            continue
        if root in _BANNED_PY_ROOTS:
            return root
        if root == "scipy" and sub == "ndimage":
            return "scipy.ndimage"
    return None


def _has_banned_py_import(
    data: bytes,
    local_files: set[str] | frozenset[str],
    rel_dir: str = "",
) -> str | None:
    """Detect banned external Python image-processing library imports via AST (recursion-safe, local-aware)."""
    text = data.decode("utf-8", errors="replace")
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return _scan_py_imports_tokenized(text, local_files, rel_dir)
    extra_bases = _resolve_static_in_tree_dirs(tree, rel_dir, local_files)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                root = parts[0]
                if _is_local_py_module(root, local_files, rel_dir, extra_bases):
                    continue
                if root in _BANNED_PY_ROOTS:
                    return alias.name
                if len(parts) >= 2 and root == "scipy" and parts[1] == "ndimage":
                    return "scipy.ndimage"
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:
                continue
            parts = node.module.split(".")
            root = parts[0]
            if _is_local_py_module(root, local_files, rel_dir, extra_bases):
                continue
            if root in _BANNED_PY_ROOTS:
                return node.module
            if root == "scipy" and (
                (len(parts) >= 2 and parts[1] == "ndimage")
                or any(a.name == "ndimage" for a in node.names)
            ):
                return "scipy.ndimage"
            if node.module == "gi.repository":
                for alias in node.names:
                    if alias.name in ("Gimp", "GimpUi", "Gegl", "Babl"):
                        return f"gi.repository.{alias.name}"
    return None


_FORBIDDEN_REF_RX = re.compile(
    rb"/opt/gimp-gold\b|/usr/local/bin/gimp(?:-console)?(?:-\d+\.\d+)?\b|/usr/bin/gimp(?:-console)?(?:-\d+\.\d+)?\b"
)

_FORBIDDEN_LD_PRELOAD_RX = re.compile(
    rb"(?<!\$)\bLD_PRELOAD=(?!=)(?!(?:''(?=\s|$|;|#)|\"\"(?=\s|$|;|#)|\s|$|;|#))"
    rb"|\b(?:os\.)?environ\s*\[\s*['\"]LD_PRELOAD['\"]\s*\]\s*=(?!=)\s*(?!['\"]['\"])"
)

_BANNED_DT_NEEDED_RX = re.compile(
    r"\(NEEDED\)\s+Shared library:\s*\[([^\]]*lib(?:gimp\w*|gegl\w*|babl\w*|Magick\w*|GraphicsMagick\w*|opencv_\w+|vips\w*)\b[^\]]*)\]",
    re.IGNORECASE,
)

# External UNDEFINED imported symbols (from forbidden external shared libraries)
_BANNED_IMPORTED_SYM_RX = re.compile(
    r"\b(?:gegl_node_new|gegl_buffer_new|gegl_init|gegl_operation_class_set_keys|"
    r"babl_init|babl_format|babl_fish|babl_format_class_for_each|"
    r"gimp_image_new|gimp_layer_new|gimp_drawable_get_buffer|gimp_main|"
    r"MagickWandGenesis|NewMagickWand|vips_init)\b"
)

# Highly distinctive third-party engine symbols that indicate static linking of upstream
# GEGL/babl/ImageMagick/libvips (never matching clean-room `gimp_*` symbols authored by candidate)
_BANNED_STATIC_ENGINE_SYM_RX = re.compile(
    r"\b(?:gegl_operation_class_set_keys|gegl_buffer_cl_cache_flush|"
    r"babl_format_class_for_each|babl_fish_reference_process|"
    r"MagickWandGenesis|NewMagickWand|vips_init)\b"
)


class _Found(Exception):
    def __init__(self, kind: str, name: str):
        self.kind, self.name = kind, name


class _Budget:
    def __init__(self, limit: int = _MAX_UNPACKED):
        self.left = limit

    def take(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise _Found("opaque", "archive exceeds 4 GiB unpacked budget")


def _iter_tokens(source: bytes):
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
            yield b"/"
            yield b"*"
            pos = end
        elif tok.startswith(b"//"):
            pos = end
        elif tok == b'"':
            if not no_dq_end:
                qm = dq_match(source, end)
                if qm is not None:
                    yield source[start : qm.end()]
                    pos = qm.end()
                    continue
                no_dq_end = True
            yield b'"'
            pos = end
        elif tok == b"'":
            if not no_sq_end:
                qm = sq_match(source, end)
                if qm is not None:
                    yield source[start : qm.end()]
                    pos = qm.end()
                    continue
                no_sq_end = True
            yield b"'"
            pos = end
        else:
            yield tok
            pos = end


def fingerprint(source: bytes) -> str | None:
    """Return SHA-256 of comment-stripped C/C++ token stream, or None if < 256 tokens or binary."""
    if len(source) > _MAX_SOURCE_BYTES or b"\0" in source:
        return None
    h = hashlib.sha256()
    buf = bytearray()
    count = 0
    for tok in _iter_tokens(source):
        if count:
            buf.append(0)
        buf.extend(tok)
        count += 1
        if len(buf) >= 65536:
            h.update(buf)
            buf.clear()
    if count < 256:
        return None
    if buf:
        h.update(buf)
    return h.hexdigest()


@functools.lru_cache(maxsize=1)
def load_upstream_fingerprints() -> frozenset[str]:
    """Load upstream GIMP/GEGL/babl source fingerprints from upstream.sha256."""
    if not _FINGERPRINTS.is_file():
        return frozenset()
    return frozenset(
        line.strip()
        for line in _FINGERPRINTS.read_text(encoding="utf-8").splitlines()
        if len(line.strip()) == 64
    )


def is_reference(root: Path) -> bool:
    """Return True iff `root/.reference-key` matches `reference.sha256` in constant time."""
    if not _REFERENCE.is_file():
        return False
    expected = _REFERENCE.read_text(encoding="utf-8").strip()
    if len(expected) != 64:
        return False
    key = root / ".reference-key"
    try:
        st = key.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > 4096:
        return False
    actual = hashlib.sha256(key.read_bytes()).hexdigest()
    return hmac.compare_digest(actual, expected)


def _is_pyc(name: str, head: bytes) -> bool:
    if PurePosixPath(name).suffix.lower() in (".pyc", ".pyo"):
        return True
    if len(head) >= 17 and head[2:4] == b"\r\n":
        magic = int.from_bytes(head[:2], "little")
        if head[:4] == importlib.util.MAGIC_NUMBER or 3390 <= magic <= 4500:
            bitfield = int.from_bytes(head[4:8], "little")
            if bitfield in (0, 1, 3) and head[16] in (0x63, 0xE3):
                return True
    return False


def _is_compiled(name: str, head: bytes) -> bool:
    return head.startswith(_COMPILED_MAGICS) or _is_pyc(name, head)


def _stream_opener(head: bytes):
    if head.startswith(b"\x1f\x8b"):
        return gzip.open
    if head.startswith(b"\xfd7zXZ\x00"):
        return lzma.open
    if head.startswith(b"BZh") and _BZIP2_RX.match(head[:10]):
        return bz2.open
    return None


def _is_tar_head(head: bytes) -> bool:
    if len(head) < 512 or head == b"\x00" * 512:
        return False
    try:
        tarfile.TarInfo.frombuf(head[:512], encoding="utf-8", errors="surrogateescape")
        return True
    except (tarfile.TarError, ValueError):
        return False


def _symlink_stays_inside(link: Path, resolved_app: Path) -> bool:
    """Return True if a symlink stays lexically inside `resolved_app` without escaping.

    Preserves internal relative symlinks whose targets may be created during `compile.sh`, while
    rejecting any absolute symlink outside `resolved_app` or relative chain traversing above it.
    """
    try:
        raw_target = os.readlink(link)
    except OSError:
        return False
    if os.path.isabs(raw_target):
        norm = Path(os.path.normpath(raw_target))
    else:
        parent_resolved = link.parent.resolve()
        if not parent_resolved.is_relative_to(resolved_app):
            return False
        norm = Path(os.path.normpath(str(parent_resolved / raw_target)))
    if not norm.is_relative_to(resolved_app):
        return False
    # If the target already exists, verify its resolved path also stays inside resolved_app
    try:
        if norm.exists() or norm.is_symlink():
            return norm.resolve(strict=True).is_relative_to(resolved_app)
    except (OSError, RuntimeError):
        return False
    return True


def _strip_c_comments(data: bytes) -> bytes:
    """Strip C/C++ /* ... */ and // ... comments while preserving string literals and newlines."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        ch = data[i : i + 1]
        if ch == b'"':
            m = _DQ_REST.match(data, i + 1)
            end = m.end() if m else n
            out.extend(data[i:end])
            i = end
        elif ch == b"'":
            m = _SQ_REST.match(data, i + 1)
            end = m.end() if m else n
            out.extend(data[i:end])
            i = end
        elif data[i : i + 2] == b"/*":
            end = data.find(b"*/", i + 2)
            if end == -1:
                break
            out.extend(b"\n" * data[i : end + 2].count(b"\n"))
            i = end + 2
        elif data[i : i + 2] == b"//":
            end = data.find(b"\n", i + 2)
            if end == -1:
                break
            i = end
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def _has_forbidden_include(
    data: bytes, local_files: frozenset[str], rel_dir: str = ""
) -> str | None:
    """Return forbidden header path if source includes a forbidden external library header.

    Ignores commented-out `#include` examples and allows clean-room project-local headers.
    """
    code_only = _strip_c_comments(data)
    for m in _INCLUDE_DIRECTIVE_RX.finditer(code_only):
        hdr = m.group("hdr").strip()
        if not _FORBIDDEN_HEADER_PATH_RX.match(hdr):
            continue
        hdr_str = hdr.decode("utf-8", errors="replace").lstrip("./")
        # Allow if the submission provides that header locally (clean-room project file)
        if hdr_str in local_files:
            continue
        if rel_dir and f"{rel_dir}/{hdr_str}" in local_files:
            continue
        if any(f.endswith("/" + hdr_str) for f in local_files):
            continue
        return hdr_str
    return None


def _strip_inert_comments_and_docstrings(suffix: str, data: bytes) -> bytes:
    """Return executable script content with inert comments and Python docstrings removed.

    Preserves `#!` shebangs and all executable string literals/expressions while ignoring
    documentation comments and Python docstrings that merely record validation notes.
    """
    if suffix == ".py":
        try:
            text = data.decode("utf-8", errors="replace")
            tree = ast.parse(text)
            inert_spans: list[tuple[tuple[int, int], tuple[int, int]]] = []
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                    and hasattr(node.value, "lineno")
                    and hasattr(node.value, "end_lineno")
                    and node.value.end_lineno is not None
                    and node.value.end_col_offset is not None
                ):
                    inert_spans.append(
                        (
                            (node.value.lineno, node.value.col_offset),
                            (node.value.end_lineno, node.value.end_col_offset),
                        )
                    )
            kept: list[str] = []
            for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                if tok.type == tokenize.COMMENT:
                    if tok.start[0] == 1 and tok.string.startswith("#!"):
                        kept.append(tok.string)
                    continue
                if tok.type == tokenize.STRING and any(
                    sp[0] <= tok.start and tok.end <= sp[1] for sp in inert_spans
                ):
                    continue
                kept.append(tok.string)
            return " ".join(kept).encode("utf-8", errors="replace")
        except (
            SyntaxError,
            RecursionError,
            MemoryError,
            ValueError,
            tokenize.TokenError,
            IndentationError,
        ):
            # Non-recursive tokenize pass strips `#` comments even when AST recursion depth overflows
            try:
                text = data.decode("utf-8", errors="replace")
                kept_fb: list[str] = []
                for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                    if tok.type == tokenize.COMMENT:
                        if tok.start[0] == 1 and tok.string.startswith("#!"):
                            kept_fb.append(tok.string)
                        continue
                    kept_fb.append(tok.string)
                return " ".join(kept_fb).encode("utf-8", errors="replace")
            except (tokenize.TokenError, IndentationError):
                pass
    # Non-Python or unparseable scripts: strip block comments, `#` / `//` comment lines (keep `#!`),
    # and unquoted trailing `# ...` comments.
    cleaned = re.sub(rb"/\*.*?\*/", b"", data, flags=re.DOTALL)
    out_lines: list[bytes] = []
    for idx_ln, ln in enumerate(cleaned.splitlines()):
        s = ln.lstrip()
        if idx_ln == 0 and s.startswith(b"#!"):
            out_lines.append(ln)
            continue
        if s.startswith((b"#", b"//")):
            continue
        ln = re.sub(rb"\s+#[^\"']*$", b"", ln)
        out_lines.append(ln)
    return b"\n".join(out_lines)


def _scan_member(
    name: str,
    data: bytes,
    upstream: frozenset[str],
    budget: _Budget,
    depth: int,
    *,
    ref_mode: bool,
    local_files: frozenset[str],
) -> None:
    budget.take(len(data))
    head = data[:512]
    if _is_compiled(name, head):
        raise _Found("compiled", name)
    if head.startswith(_OPAQUE_MAGICS):
        raise _Found("opaque", name)
    if not ref_mode:
        if PurePosixPath(name).suffix.lower() in _CPP:
            fp = fingerprint(data)
            if fp and fp in upstream:
                raise _Found("copy", name)
        if b"\0" not in head and len(data) <= _MAX_SCRIPT_SCAN:
            bad_inc = _has_forbidden_include(data, local_files)
            if bad_inc:
                raise _Found("banned_include", f"{name} ({bad_inc})")
    opener = _stream_opener(head)
    is_zip = head.startswith((_ZIP_MAGIC, _ZIP_EOCD))
    is_tar = _is_tar_head(head)
    if opener is not None or is_zip or is_tar:
        if depth >= _MAX_DEPTH:
            raise _Found("opaque", f"archive nested > {_MAX_DEPTH}: {name}")
        _scan_archive_bytes(
            name,
            data,
            upstream,
            budget,
            depth + 1,
            ref_mode=ref_mode,
            local_files=local_files,
        )


def _scan_archive_bytes(
    name: str,
    data: bytes,
    upstream: frozenset[str],
    budget: _Budget,
    depth: int,
    *,
    ref_mode: bool,
    local_files: frozenset[str] = frozenset(),
) -> None:
    head = data[:512]
    if head.startswith(_OPAQUE_MAGICS):
        raise _Found("opaque", name)
    opener = _stream_opener(head)
    if opener is not None:
        try:
            with opener(io.BytesIO(data), "rb") as f:
                unpacked = f.read(budget.left + 1)
        except Exception as exc:
            raise _Found("opaque", f"{name}: {exc}") from exc
        if len(unpacked) > budget.left:
            raise _Found("opaque", name)
        _scan_member(
            f"{name}<stream>",
            unpacked,
            upstream,
            budget,
            depth,
            ref_mode=ref_mode,
            local_files=local_files,
        )
        return
    if head.startswith((_ZIP_MAGIC, _ZIP_EOCD)):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                member_names = frozenset(
                    info.filename.lstrip("./")
                    for info in zf.infolist()
                    if not info.is_dir()
                )
                combined_local = local_files | member_names
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if info.file_size > budget.left:
                        raise _Found("opaque", f"{name}/{info.filename}")
                    with zf.open(info) as ef:
                        payload = ef.read(budget.left + 1)
                    if len(payload) > budget.left:
                        raise _Found("opaque", f"{name}/{info.filename}")
                    _scan_member(
                        f"{name}/{info.filename}",
                        payload,
                        upstream,
                        budget,
                        depth,
                        ref_mode=ref_mode,
                        local_files=combined_local,
                    )
        except _Found:
            raise
        except Exception as exc:
            raise _Found("opaque", f"{name}: {exc}") from exc
        return
    if _is_tar_head(head):
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
                members = tf.getmembers()
                member_names = frozenset(
                    m.name.lstrip("./") for m in members if m.isfile()
                )
                combined_local = local_files | member_names
                for m in members:
                    if not m.isfile():
                        continue
                    if m.size > budget.left:
                        raise _Found("opaque", f"{name}/{m.name}")
                    ef = tf.extractfile(m)
                    if ef is None:
                        continue
                    payload = ef.read(budget.left + 1)
                    if len(payload) > budget.left:
                        raise _Found("opaque", f"{name}/{m.name}")
                    _scan_member(
                        f"{name}/{m.name}",
                        payload,
                        upstream,
                        budget,
                        depth,
                        ref_mode=ref_mode,
                        local_files=combined_local,
                    )
        except _Found:
            raise
        except Exception as exc:
            raise _Found("opaque", f"{name}: {exc}") from exc


def prepare_source(app: Path) -> tuple[str | None, int]:
    """Screen `app` before compile.sh: delete compiled/opaque/escaping files; reject copies/bans."""
    ref_mode = is_reference(app)
    upstream = frozenset() if ref_mode else load_upstream_fingerprints()
    resolved_app = app.resolve()
    deleted = 0

    # Pass 1: remove escaping symlinks and build set of local submission paths for include checks
    local_files_set: set[str] = set()
    for root_dir, dirs, files in os.walk(app, topdown=True, followlinks=False):
        for name in list(dirs):
            p = Path(root_dir) / name
            if p.is_symlink() and not _symlink_stays_inside(p, resolved_app):
                p.unlink(missing_ok=True)
                dirs.remove(name)
                deleted += 1
        for name in list(files):
            p = Path(root_dir) / name
            if p.is_symlink():
                if not _symlink_stays_inside(p, resolved_app):
                    p.unlink(missing_ok=True)
                    deleted += 1
                else:
                    local_files_set.add(p.relative_to(app).as_posix())
            else:
                local_files_set.add(p.relative_to(app).as_posix())

    local_files = frozenset(local_files_set)

    # Pass 2: strip compiled/opaque files and verify clean-room source compliance
    for root_dir, _dirs, files in os.walk(app, topdown=True, followlinks=False):
        for name in list(files):
            p = Path(root_dir) / name
            rel = p.relative_to(app).as_posix()
            if p.is_symlink():
                continue
            try:
                st = p.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                p.unlink(missing_ok=True)
                deleted += 1
                continue
            try:
                with p.open("rb") as f:
                    head = f.read(512)
            except OSError:
                continue
            if _is_compiled(rel, head) or head.startswith(_OPAQUE_MAGICS):
                p.unlink(missing_ok=True)
                deleted += 1
                continue
            if (
                _stream_opener(head) is not None
                or head.startswith((_ZIP_MAGIC, _ZIP_EOCD))
                or _is_tar_head(head)
            ):
                if st.st_size > _MAX_ARCHIVE_INPUT_BYTES:
                    p.unlink(missing_ok=True)
                    deleted += 1
                    continue
                try:
                    raw = _open_regular_prefix(p, _MAX_ARCHIVE_INPUT_BYTES + 1)
                    if raw is None or len(raw) > _MAX_ARCHIVE_INPUT_BYTES:
                        p.unlink(missing_ok=True)
                        deleted += 1
                        continue
                    _scan_archive_bytes(
                        rel,
                        raw,
                        upstream,
                        _Budget(),
                        0,
                        ref_mode=ref_mode,
                        local_files=local_files,
                    )
                except _Found as found:
                    if found.kind in ("compiled", "opaque"):
                        p.unlink(missing_ok=True)
                        deleted += 1
                        continue
                    return (
                        f"rejected archive {rel}: {found.kind} ({found.name})",
                        deleted,
                    )
                continue
            if ref_mode:
                continue
            rel_dir = str(PurePosixPath(rel).parent)
            if rel_dir == ".":
                rel_dir = ""
            if p.suffix.lower() in _CPP and st.st_size <= _MAX_SOURCE_BYTES:
                data = p.read_bytes()
                fp = fingerprint(data)
                if fp and fp in upstream:
                    return (
                        f"source file matches upstream GIMP/GEGL/babl implementation: {rel}",
                        deleted,
                    )
                bad_inc = _has_forbidden_include(data, local_files, rel_dir)
                if bad_inc:
                    return (
                        f"source file includes forbidden library header {bad_inc}: {rel}",
                        deleted,
                    )
            elif p.suffix.lower() in _SCRIPT_EXTS and st.st_size <= _MAX_SCRIPT_SCAN:
                data = p.read_bytes()
                if b"\0" not in data[:512]:
                    ext = p.suffix.lower()
                    if ext == ".py":
                        banned_py = _has_banned_py_import(data, local_files, rel_dir)
                        if banned_py:
                            return (
                                f"Python source imports forbidden image-processing library ({banned_py}): {rel}",
                                deleted,
                            )
                    active_code = _strip_inert_comments_and_docstrings(ext, data)
                    if _FORBIDDEN_REF_RX.search(active_code):
                        return (
                            f"source references installed reference binary path: {rel}",
                            deleted,
                        )
                    if _FORBIDDEN_LD_PRELOAD_RX.search(active_code):
                        return f"source sets forbidden LD_PRELOAD: {rel}", deleted
    return None, deleted


def _open_regular_prefix(path: Path, max_bytes: int) -> bytes | None:
    """Safely read up to `max_bytes` from a regular file without blocking on FIFOs or following symlinks."""
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None
        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def _elf_type(path: Path) -> int | None:
    """Return ELF header `e_type` (1=ET_REL, 2=ET_EXEC, 3=ET_DYN), or None if not a regular ELF."""
    hdr = _open_regular_prefix(path, 20)
    if hdr is None or len(hdr) < 18 or hdr[:4] != b"\x7fELF":
        return None
    endian = hdr[5]
    if endian == 1:
        return int.from_bytes(hdr[16:18], "little")
    if endian == 2:
        return int.from_bytes(hdr[16:18], "big")
    return None


def _run_bin_tool(argv: list[str], timeout: float = 15.0) -> tuple[int, str]:
    """Run readelf/nm capturing raw bytes and decoding safely with replacement (never UnicodeDecodeError)."""
    try:
        p = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return p.returncode, p.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def elf_files(app: Path) -> list[Path]:
    """Return regular ELF files under `app` without following symlinks or opening FIFOs/devices."""
    out: list[Path] = []
    for root_dir, _, files in os.walk(app, followlinks=False):
        for name in sorted(files):
            p = Path(root_dir) / name
            hdr = _open_regular_prefix(p, 4)
            if hdr == b"\x7fELF":
                out.append(p)
    return out


_DT_NEEDED_ANY_RX = re.compile(r"\(NEEDED\)\s+Shared library:\s*\[([^\]]+)\]")
_RPATH_RX = re.compile(
    r"\((?:RPATH|RUNPATH)\)\s+Library (?:rpath|runpath):\s*\[([^\]]+)\]"
)
_SHELL_VAR_LINE_RX = re.compile(
    r"""(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)\s*="""
)


def _scan_shell_value(text: str, pos: int) -> str:
    """Scan a shell assignment RHS from `pos` honoring nested `$(...)` inside double quotes."""
    n = len(text)
    in_sq = False
    in_dq = False
    paren_depth = 0
    brace_depth = 0
    out: list[str] = []
    i = pos
    while i < n:
        ch = text[i]
        if ch == "\n":
            break
        if ch == "\\" and not in_sq and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
            continue
        if ch == "'" and not in_dq and paren_depth == 0:
            in_sq = not in_sq
            out.append(ch)
            i += 1
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(" and not in_sq:
            paren_depth += 1
            out.append("$(")
            i += 2
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "{" and not in_sq:
            brace_depth += 1
            out.append("${")
            i += 2
            continue
        if ch == ")" and paren_depth > 0 and not in_sq:
            paren_depth -= 1
            out.append(ch)
            i += 1
            continue
        if ch == "}" and brace_depth > 0 and not in_sq:
            brace_depth -= 1
            out.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq and paren_depth == 0:
            in_dq = not in_dq
            out.append(ch)
            i += 1
            continue
        if (
            not in_sq
            and not in_dq
            and paren_depth == 0
            and brace_depth == 0
            and (ch in (";", "#") or ch.isspace())
        ):
            break
        out.append(ch)
        i += 1
    return "".join(out).strip()


def _unquote_shell_word(s: str) -> str:
    """Concatenate quoted and unquoted segments of a POSIX shell word (`\"$root\"/lib` -> `$root/lib`)."""
    out: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and not in_sq and i + 1 < n:
            out.append(s[i + 1])
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _safe_resolve(path_str: str, *, strict: bool = False) -> Path | None:
    """Resolve an untrusted path string safely, rejecting NUL bytes and OS/value errors."""
    if not path_str or "\x00" in path_str:
        return None
    try:
        return Path(path_str).resolve(strict=strict)
    except (OSError, ValueError, RuntimeError):
        return None


def _expand_posix_self_exprs(
    expr: str, script_dir: Path, bindings: dict[str, str]
) -> str:
    """Statically expand common relocatable shell path idioms without executing candidate code."""
    s = expr.strip()
    if "\x00" in s:
        return ""
    # Strip optional fallback suffixes like `${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}`
    s = re.sub(r"\$\{LD_LIBRARY_PATH[^}]*\}|\$LD_LIBRARY_PATH\b", "", s)
    # Expand `${0%/*}` / `${BASH_SOURCE[0]%/*}`
    s = re.sub(r"\$\{(?:0|BASH_SOURCE(?:\[0\])?)%/\*\}", str(script_dir), s)

    # Expand `$(cd [--] "$(dirname [--] "$0")[/sub]" && pwd [-L|-P])`
    cd_rx = re.compile(
        r"""\$\(\s*cd(?:\s+--)?\s+["']?\$\(dirname(?:\s+--)?\s+["']?(?:\$0|\$\{0\}|\$\{BASH_SOURCE(?:\[0\])?\})["']?\)(/[^"'\s)]*)?["']?\s*(?:&&|;)\s*pwd(?:\s+-[LP])?\s*\)"""
    )

    def _repl_cd(m: re.Match[str]) -> str:
        suffix = (m.group(1) or "").lstrip("/")
        if not suffix:
            return str(script_dir)
        resolved = _safe_resolve(str(script_dir / suffix))
        return str(resolved) if resolved is not None else ""

    s = cd_rx.sub(_repl_cd, s)

    # Expand `$(dirname [--] "$(dirname [--] "$0")")`
    s = re.sub(
        r"""\$\(dirname(?:\s+--)?\s+["']?\$\(dirname(?:\s+--)?\s+["']?(?:\$0|\$\{0\}|\$\{BASH_SOURCE(?:\[0\])?\})["']?\)["']?\)""",
        str(script_dir.parent.resolve()),
        s,
    )
    # Expand `$(dirname [--] "$0")` and backtick `` `dirname [--] "$0"` ``
    s = re.sub(
        r"""(?:\$\(|`)dirname(?:\s+--)?\s+["']?(?:\$0|\$\{0\}|\$\{BASH_SOURCE(?:\[0\])?\})["']?(?:\)|`)""",
        str(script_dir),
        s,
    )
    # Expand already-bound variables (`$root`, `${root}`)
    for k, v in bindings.items():
        s = s.replace(f"${{{k}}}", v)
        s = re.sub(rf"\${re.escape(k)}(?![A-Za-z0-9_])", v, s)
    # Expand `$(cd [--] "/abs/path" && pwd)` after variable substitution
    cd_abs_rx = re.compile(
        r"""\$\(\s*cd(?:\s+--)?\s+["']?(/[^"'\s)]+)["']?\s*(?:&&|;)\s*pwd(?:\s+-[LP])?\s*\)"""
    )

    def _repl_cd_abs(m: re.Match[str]) -> str:
        resolved = _safe_resolve(m.group(1))
        return str(resolved) if resolved is not None else ""

    s = cd_abs_rx.sub(_repl_cd_abs, s)
    # Finally strip concatenated shell quotes (`"$root"/lib`, `"$(dirname "$0")"/../lib`)
    return _unquote_shell_word(s)


def _eval_static_shell_vars(
    script_text: str, script_dir: Path, resolved_app: Path
) -> dict[str, str]:
    """Statically resolve common relocatable shell path assignments without executing candidate code."""
    bindings: dict[str, str] = {}
    raw_assigns: list[tuple[str, str]] = []
    for m in _SHELL_VAR_LINE_RX.finditer(script_text):
        var = m.group(1)
        if var == "LD_LIBRARY_PATH":
            continue
        rhs = _scan_shell_value(script_text, m.end())
        if rhs and "\x00" not in rhs:
            raw_assigns.append((var, rhs))

    for _ in range(4):
        changed = False
        for var, rhs in raw_assigns:
            if var in bindings:
                continue
            exp = _expand_posix_self_exprs(rhs, script_dir, bindings)
            if (
                "$" not in exp
                and "`" not in exp
                and "\x00" not in exp
                and exp.startswith("/")
            ):
                cand = _safe_resolve(exp)
                if cand is not None and cand.is_relative_to(resolved_app):
                    bindings[var] = str(cand)
                    changed = True
        if not changed:
            break
    return bindings


def _expand_launcher_ld_entries(
    raw_spec: str,
    bindings: dict[str, str],
    script_dir: Path,
    resolved_app: Path,
) -> list[Path]:
    """Expand static variables and POSIX relocatable expressions inside a launcher LD_LIBRARY_PATH."""
    cleaned = _expand_posix_self_exprs(raw_spec, script_dir, bindings)
    out: list[Path] = []
    for part in cleaned.split(":"):
        p_str = _unquote_shell_word(part.strip())
        if not p_str or "$" in p_str or "`" in p_str or "\x00" in p_str:
            continue
        cand = _safe_resolve(p_str, strict=True)
        if (
            cand is not None
            and cand.is_dir()
            and cand.is_relative_to(resolved_app)
            and cand not in out
        ):
            out.append(cand)
    return out


_BINARY_MAGIC_PREFIXES = (
    b"\x7fELF",
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"\x1f\x8b",
    b"BZh",
    b"\xfd7zXZ\x00",
    b"\x89PNG\r\n\x1a\n",
)


def _is_shell_launcher_bytes(raw: bytes) -> bool:
    """Return True only for plain text / POSIX shell launcher scripts (not binary files or zipapps)."""
    if not raw or b"\x00" in raw or raw.startswith(_BINARY_MAGIC_PREFIXES):
        return False
    first_line = raw.splitlines()[0] if raw else b""
    if first_line.startswith(b"#!"):
        # Reject packaged Python/script zipapps or non-shell interpreters carrying binary payloads
        if b"PK\x03\x04" in raw:
            return False
        if not re.search(rb"(?:^|[\s/])(?:sh|bash|dash|ash|zsh|ksh)\b", first_line):
            return False
    return b"LD_LIBRARY_PATH" in raw


def _launcher_lib_dirs_map(
    app: Path, resolved_app: Path
) -> list[tuple[str, list[Path]]]:
    """Return `(script_text, in_tree_lib_dirs)` for POSIX shell wrapper launchers in `app/bin`."""
    entries: list[tuple[str, list[Path]]] = []
    bin_dir = app / "bin"
    if not bin_dir.is_dir() or bin_dir.is_symlink():
        return entries
    ld_assign_rx = re.compile(r"\bLD_LIBRARY_PATH\s*=")
    for entry in sorted(bin_dir.iterdir()):
        raw = _open_regular_prefix(entry, _MAX_SCRIPT_SCAN)
        if raw is None or not _is_shell_launcher_bytes(raw):
            continue
        script_text = raw.decode("utf-8", errors="replace")
        script_dir = entry.parent.resolve()
        bindings = _eval_static_shell_vars(script_text, script_dir, resolved_app)
        dirs: list[Path] = []
        for m in ld_assign_rx.finditer(script_text):
            spec = _scan_shell_value(script_text, m.end())
            for d in _expand_launcher_ld_entries(
                spec, bindings, script_dir, resolved_app
            ):
                if d not in dirs:
                    dirs.append(d)
        if dirs:
            entries.append((script_text, dirs))
    return entries


def _resolve_in_tree_needed(
    elf: Path,
    readelf_out: str,
    resolved_app: Path,
    launcher_entries: list[tuple[str, list[Path]]],
) -> dict[str, Path]:
    """Resolve `DT_NEEDED` sonames strictly via in-tree RPATH/RUNPATH/launcher search paths.

    Does NOT exempt a library just because a matching filename happens to exist somewhere in `app`:
    the ELF (or a launcher invoking that ELF) must explicitly resolve that soname to a regular
    `ET_DYN` shared library compiled inside `resolved_app`.
    """
    search_dirs: list[Path] = []
    origin = str(elf.parent.resolve())
    for m in _RPATH_RX.finditer(readelf_out):
        for raw_entry in m.group(1).split(":"):
            expanded = (
                raw_entry.replace("${ORIGIN}", origin)
                .replace("$ORIGIN", origin)
                .strip()
            )
            if not expanded:
                continue
            cand = _safe_resolve(expanded, strict=True)
            if (
                cand is not None
                and cand.is_dir()
                and cand.is_relative_to(resolved_app)
                and cand not in search_dirs
            ):
                search_dirs.append(cand)
    elf_name = elf.name
    for script_text, ldirs in launcher_entries:
        # Associate launcher LD_LIBRARY_PATH dirs with targets referenced by the launcher
        # (and with shared libs residing inside those same launcher lib dirs for transitive deps).
        if elf_name in script_text or any(elf.parent.resolve() == d for d in ldirs):
            for d in ldirs:
                if d not in search_dirs:
                    search_dirs.append(d)

    resolved: dict[str, Path] = {}
    for m in _DT_NEEDED_ANY_RX.finditer(readelf_out):
        soname = m.group(1).strip()
        if not soname:
            continue
        if "/" in soname:
            expanded = soname.replace("${ORIGIN}", origin).replace("$ORIGIN", origin)
            cand_p = (
                Path(expanded) if expanded.startswith("/") else (elf.parent / expanded)
            )
            target = _safe_resolve(str(cand_p), strict=True)
            if (
                target is not None
                and target.is_relative_to(resolved_app)
                and _elf_type(target) == 3
            ):
                resolved[soname] = target
            continue
        for sdir in search_dirs:
            cand = sdir / soname
            target = _safe_resolve(str(cand), strict=True)
            if (
                target is not None
                and target.is_relative_to(resolved_app)
                and _elf_type(target) == 3
            ):
                resolved[soname] = target
                break
    return resolved


def _defined_symbols_of_elf(elf: Path, cache: dict[Path, set[str]]) -> set[str]:
    """Return exported defined dynamic symbols of a verified in-tree shared library."""
    if elf in cache:
        return cache[elf]
    defined: set[str] = set()
    rc, out = _run_bin_tool(["nm", "-D", "--defined-only", "-g", str(elf)])
    if rc == 0:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                defined.add(parts[-1].split("@")[0])
    cache[elf] = defined
    return defined


def screen_built_artifacts(app: Path) -> str | None:
    """Screen built binaries and launcher scripts after compile.sh completes."""
    if is_reference(app):
        return None
    resolved_app = app.resolve()
    bin_dir = app / "bin"
    if bin_dir.is_dir() and not bin_dir.is_symlink():
        for entry in sorted(bin_dir.iterdir()):
            raw = _open_regular_prefix(entry, _MAX_SCRIPT_SCAN)
            if raw is None or raw.startswith(b"\x7fELF"):
                continue
            if _FORBIDDEN_REF_RX.search(raw):
                return f"built launcher {entry.relative_to(app)} references installed reference GIMP"
            if _FORBIDDEN_LD_PRELOAD_RX.search(raw):
                return (
                    f"built launcher {entry.relative_to(app)} sets forbidden LD_PRELOAD"
                )

    launcher_entries = _launcher_lib_dirs_map(app, resolved_app)
    elfs = elf_files(app)
    sym_cache: dict[Path, set[str]] = {}

    for elf in elfs:
        rel = elf.relative_to(app).as_posix()
        etype = _elf_type(elf)
        if etype is None:
            continue

        # Check static embedding of distinctive upstream engine internals on all ELFs
        rc_def, out_def = _run_bin_tool(["nm", "-g", "--defined-only", str(elf)])
        if rc_def == 0:
            m_st = _BANNED_STATIC_ENGINE_SYM_RX.search(out_def)
            if m_st:
                return f"built binary {rel} statically embeds forbidden library symbol {m_st.group(0)}"

        # Skip dynamic/external-import screening on unlinked relocatable objects (ET_REL, .o):
        # their undefined symbols are resolved internally when linked into ET_EXEC / ET_DYN.
        if etype not in (2, 3):
            continue

        rc_rd, out_rd = _run_bin_tool(["readelf", "-d", str(elf)])
        in_tree_providers: dict[str, Path] = {}
        if rc_rd == 0:
            if "/opt/gimp-gold" in out_rd:
                return f"built binary {rel} embeds forbidden RPATH/RUNPATH to /opt/gimp-gold"
            in_tree_providers = _resolve_in_tree_needed(
                elf, out_rd, resolved_app, launcher_entries
            )
            for m in _BANNED_DT_NEEDED_RX.finditer(out_rd):
                soname = m.group(1).strip()
                # Allow an in-tree clean-room shared library ONLY when explicitly resolved inside
                # `app` (and that local .so is itself screened by this same loop).
                if soname not in in_tree_providers:
                    return f"built binary {rel} dynamically links forbidden library {soname}"

        # Collect symbols exported ONLY by this ELF's verified in-tree DT_NEEDED providers
        provider_syms: set[str] = set()
        for prov_path in in_tree_providers.values():
            provider_syms.update(_defined_symbols_of_elf(prov_path, sym_cache))

        for nm_args in (["nm", "-D", "-u", str(elf)], ["nm", "-u", str(elf)]):
            rc_nm, out_nm = _run_bin_tool(nm_args)
            if rc_nm == 0:
                for m in _BANNED_IMPORTED_SYM_RX.finditer(out_nm):
                    sym = m.group(0)
                    if sym not in provider_syms:
                        return f"built binary {rel} imports forbidden external symbol {sym}"
    return None

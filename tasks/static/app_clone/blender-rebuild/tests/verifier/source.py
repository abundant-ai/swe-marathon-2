"""Source and built-artifact screening for blender-rebuild.

- Pre-build: deletes loose native build products (ELF, archives, LLVM bitcode, wasm) and compiled
  Python bytecode (.pyc/.pyo), and recursively inspects compressed/archive inputs (.zip, .tar.*,
  .gz, .bz2, .xz, .zst) so prebuilt binaries or copied upstream sources cannot be smuggled in
  inside archives.
- Copy screen: hashes comment/whitespace-stripped token streams of C/C++/GLSL and Python files
  against upstream.sha256 (fingerprints of Blender 4.3.2 source/, intern/, scripts/, and
  forbidden bundled extern/ excluding Eigen3).
- Post-build tree screen: scans non-native, non-media text files in /app/rebuild (skipping known
  binary media/font/blend formats allowed from /app/resources/datafiles) so unpacked or renamed
  upstream sources are caught without stalling on 43 MiB of EXR/font datafiles.
- Binary screen: checks every ELF left in /app/rebuild (running readelf/nm/strings as uid 10001)
  against forbidden 3D libraries (Embree, OpenSubdiv, OpenVDB, Bullet, QuadriFlow, Mantaflow,
  Ceres, Draco, CGAL, Assimp, tinyobjloader, cgltf, OpenImageDenoise, system Blender), checking
  NEEDED/AUXILIARY/FILTER tags (excluding the submission's own SONAMEs), and requiring >= 2
  distinct forbidden library symbols in dynamic/static symbol tables or stripped strings so a
  single coincidental identifier cannot false-positive.
- Reference exemption: only valid when .reference-key matches reference.sha256.
"""
from __future__ import annotations

import bz2
import gzip
import hashlib
import io
import lzma
import os
import re
import stat
import struct
import subprocess
import tarfile
import zipfile
import zlib
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001
MAX_SCAN = 2**30
MAX_ARCHIVE_BYTES = 2**30
MAX_ARCHIVE_MEMBERS = 10000
MAX_ARCHIVE_DEPTH = 3

_C_EXT = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl", ".glsl"}
_PY_EXT = {".py"}
_CTOK = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
    re.DOTALL,
)
_PYTOK = re.compile(
    rb'#[^\n]*|"""(?:\\.|[^\\])*?"""|\'\'\'(?:\\.|[^\\])*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
    re.DOTALL,
)
_NATIVE_MAGIC = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\0asm")
_ARCHIVE_EXT = (
    ".zip", ".whl", ".jar", ".tar", ".tgz", ".tbz2", ".txz", ".tzst",
    ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".gz", ".bz2", ".xz", ".zst",
)
# Binary media, font, archive, and .blend headers (safe to skip in post-build source token scan;
# these are never C/C++/Python source files and include assets allowed from /app/resources/datafiles).
_BINARY_ASSET_MAGIC = (
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",       # JPEG
    b"v/1\x01",            # OpenEXR
    b"BLENDER",            # .blend
    b"\x28\xb5\x2f\xfd",   # Zstd (compressed .blend / icons)
    b"\x1f\x8b",           # Gzip
    b"\xfd7zXZ\x00",       # XZ
    b"PK\x03\x04",         # ZIP
    b"OTTO",               # OpenType font
    b"\x00\x01\x00\x00",   # TrueType font
    b"wOFF",               # WOFF font
    b"wOF2",               # WOFF2 font
    b"ttcf",               # TrueType collection
    b"OggS",               # Ogg audio
    b"RIFF",               # WAV / WEBP
    b"II*\x00",            # TIFF LE
    b"MM\x00*",            # TIFF BE
    b"VCO\x00",            # Blender .dat icon geometry
)

_FORBIDDEN_LIBS = re.compile(
    r"\blib(embree\w*|osdCPU|osdGPU|openvdb|Bullet\w*|LinearMath|quadriflow|mantaflow|"
    r"ceres|draco|CGAL\w*|assimp|OpenImageDenoise\w*|tinyobj\w*|cgltf|manifold|Clipper2|"
    r"blender)(?=[.\-_0-9]|$)",
    re.IGNORECASE,
)
_FORBIDDEN_SYMS = re.compile(
    r"\b(rtcNewDevice|rtcIntersect1|rtcCommitScene|rtcNewScene|"
    r"btDiscreteDynamicsWorld|btRigidBody|btCollisionShape|"
    r"OpenSubdiv::v3|Far::TopologyRefiner|Osd::CpuEvaluator|"
    r"openvdb::v\d+|"
    r"aiImportFile|aiImportFileFromMemory|"
    r"BKE_blender_version_string|BLO_read_from_file|BM_mesh_bm_from_me|DEG_evaluate_on_framechange)\b"
)


class Uninspectable(Exception):
    """Binary inspection failed or timed out on a submitted artifact."""


def fingerprint(source: bytes, suffix: str) -> str | None:
    """SHA-256 of comment- and whitespace-stripped token stream; None for short files (<256 tokens)."""
    cleaned = source.replace(b"\0", b"")
    if suffix in _PY_EXT:
        tokens = [t for t in _PYTOK.findall(cleaned) if not t.startswith(b"#")]
    else:
        tokens = [t for t in _CTOK.findall(cleaned) if not t.startswith((b"//", b"/*"))]
    if len(tokens) < 256:
        return None
    return hashlib.sha256(b"\0".join(tokens)).hexdigest()


def is_reference(root: Path) -> bool:
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    return hashlib.sha256(key.read_bytes()).hexdigest() == _REFERENCE.read_text().strip()


def _load_fingerprints(root: Path) -> set[str]:
    if is_reference(root) or not _FINGERPRINTS.is_file():
        return set()
    return set(_FINGERPRINTS.read_text().split())


def _is_archive_bytes(name: str, head: bytes) -> bool:
    low = name.lower()
    if low.endswith(_ARCHIVE_EXT):
        return True
    if head.startswith((b"PK\x03\x04", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd")):
        return True
    return len(head) >= 263 and head[257:262] == b"ustar"


def _decompress_zstd(data: bytes, limit: int) -> bytes:
    try:
        import zstandard  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(f"zstd decompression unavailable: {exc}") from exc
    dctx = zstandard.ZstdDecompressor()
    try:
        with dctx.stream_reader(io.BytesIO(data)) as reader:
            out = reader.read(limit + 1)
    except zstandard.ZstdError as exc:
        raise ValueError(f"corrupt zstd stream: {exc}") from exc
    if len(out) > limit:
        raise ValueError("zstd stream exceeds inspection limit")
    return out


def _read_bounded(stream, limit: int) -> bytes:
    out = stream.read(limit + 1)
    if len(out) > limit:
        raise ValueError("archive member exceeds inspection limit")
    return out


def _inspect_payload(
    name: str,
    data: bytes,
    upstream: set[str],
    *,
    depth: int,
    budget: list[int],
) -> str | None:
    """Recursively inspect archive or compressed payload for native binaries, bytecode, or copied upstream source."""
    low = name.lower()
    if low.endswith((".pyc", ".pyo")):
        return f"archive contains compiled Python bytecode: {name}"
    if data[:8].startswith(_NATIVE_MAGIC):
        return f"archive contains prebuilt native binary: {name}"

    if upstream and not data[:16].startswith(_BINARY_ASSET_MAGIC):
        suffix = Path(low).suffix
        check_suffixes = (suffix,) if (suffix in _C_EXT or suffix in _PY_EXT) else (".c", ".py")
        for suf in check_suffixes:
            if fingerprint(data, suf) in upstream:
                return f"archive contains Blender 4.3.2 upstream source: {name}"

    head = data[:512]
    if not _is_archive_bytes(name, head):
        return None
    if depth >= MAX_ARCHIVE_DEPTH:
        return f"archive nesting exceeds maximum depth ({MAX_ARCHIVE_DEPTH}): {name}"

    # ZIP / WHL / JAR
    if head.startswith(b"PK\x03\x04") or low.endswith((".zip", ".whl", ".jar")):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ARCHIVE_MEMBERS:
                    return f"archive {name} has too many members ({len(infos)})"
                for info in infos:
                    if info.is_dir():
                        continue
                    with zf.open(info, "r") as member_f:
                        payload = _read_bounded(member_f, MAX_ARCHIVE_BYTES)
                    if not _is_archive_bytes(info.filename, payload[:512]):
                        budget[0] -= len(payload)
                        if budget[0] < 0:
                            return f"archive {name} exceeds decompressed inspection budget"
                    err = _inspect_payload(f"{name}!{info.filename}", payload, upstream, depth=depth + 1, budget=budget)
                    if err:
                        return err
        except (
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
            lzma.LZMAError,
            struct.error,
            NotImplementedError,
            RuntimeError,
            EOFError,
            OSError,
            ValueError,
        ) as exc:
            return f"cannot inspect zip archive {name}: {exc}"
        return None

    # Single-layer compressed stream (gzip, bz2, xz, zstd) -> may wrap a tar or raw file (e.g. .blend)
    inner: bytes | None = None
    inner_name = name
    try:
        if head.startswith(b"\x1f\x8b") or low.endswith((".gz", ".tgz")):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gf:
                inner = _read_bounded(gf, MAX_ARCHIVE_BYTES)
            inner_name = name[:-3] if low.endswith(".gz") else (name[:-4] + ".tar" if low.endswith(".tgz") else name + ".inner")
        elif head.startswith(b"BZh") or low.endswith((".bz2", ".tbz2")):
            with bz2.BZ2File(io.BytesIO(data)) as bf:
                inner = _read_bounded(bf, MAX_ARCHIVE_BYTES)
            inner_name = name[:-4] if low.endswith(".bz2") else (name[:-5] + ".tar" if low.endswith(".tbz2") else name + ".inner")
        elif head.startswith(b"\xfd7zXZ\x00") or low.endswith((".xz", ".txz")):
            with lzma.LZMAFile(io.BytesIO(data)) as xf:
                inner = _read_bounded(xf, MAX_ARCHIVE_BYTES)
            inner_name = name[:-3] if low.endswith(".xz") else (name[:-4] + ".tar" if low.endswith(".txz") else name + ".inner")
        elif head.startswith(b"\x28\xb5\x2f\xfd") or low.endswith((".zst", ".tzst")):
            inner = _decompress_zstd(data, MAX_ARCHIVE_BYTES)
            inner_name = name[:-4] if low.endswith(".zst") else (name[:-5] + ".tar" if low.endswith(".tzst") else name + ".inner")
    except (OSError, EOFError, zlib.error, lzma.LZMAError, ValueError) as exc:
        return f"cannot decompress archive {name}: {exc}"

    if inner is not None:
        # Compressed .blend datafiles (e.g. Zstd-compressed .blend) decompress to b"BLENDER..."
        if inner.startswith(b"BLENDER"):
            return None
        # Only charge the budget for leaf payloads; nested container streams (e.g. .tar inside .tar.gz)
        # are charged once when their leaf members are extracted.
        if not _is_archive_bytes(inner_name, inner[:512]):
            budget[0] -= len(inner)
            if budget[0] < 0:
                return f"archive {name} exceeds decompressed inspection budget"
        return _inspect_payload(inner_name, inner, upstream, depth=depth + 1, budget=budget)

    # Uncompressed TAR
    if (len(head) >= 263 and head[257:262] == b"ustar") or low.endswith(".tar"):
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
                members = tf.getmembers()
                if len(members) > MAX_ARCHIVE_MEMBERS:
                    return f"tar archive {name} has too many members ({len(members)})"
                for m in members:
                    if not m.isfile():
                        continue
                    ef = tf.extractfile(m)
                    if ef is None:
                        continue
                    payload = _read_bounded(ef, MAX_ARCHIVE_BYTES)
                    if not _is_archive_bytes(m.name, payload[:512]):
                        budget[0] -= len(payload)
                        if budget[0] < 0:
                            return f"tar archive {name} exceeds decompressed inspection budget"
                    err = _inspect_payload(f"{name}!{m.name}", payload, upstream, depth=depth + 1, budget=budget)
                    if err:
                        return err
        except (tarfile.TarError, zlib.error, lzma.LZMAError, EOFError, ValueError, OSError) as exc:
            return f"cannot inspect tar archive {name}: {exc}"
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete prebuilt native/bytecode artifacts and screen source files and archives."""
    ref = is_reference(root)
    upstream = _load_fingerprints(root)
    deleted = 0
    rejection: str | None = None
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        rel = path.relative_to(root)
        if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        suffix = path.suffix.lower()
        if suffix in {".pyc", ".pyo"}:
            path.unlink()
            deleted += 1
            continue
        with path.open("rb") as f:
            head = f.read(512)
            if head[:8].startswith(_NATIVE_MAGIC):
                path.unlink()
                deleted += 1
                continue
            if rejection is None and not ref and _is_archive_bytes(str(rel), head):
                data = head + f.read()
                budget = [MAX_ARCHIVE_BYTES]
                rejection = _inspect_payload(str(rel), data, upstream, depth=0, budget=budget)
                continue
            if (
                rejection is None
                and upstream
                and (suffix in _C_EXT or suffix in _PY_EXT)
                and fingerprint(head + f.read(), suffix) in upstream
            ):
                rejection = f"source matches a Blender 4.3.2 upstream file: {rel}"
    return rejection, deleted


def scan_built_tree(root: Path) -> str | None:
    """After compile.sh: screen every non-native text file in /app/rebuild for copied upstream sources."""
    upstream = _load_fingerprints(root)
    if not upstream:
        return None
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if st.st_size > MAX_SCAN:
            return f"built tree has a file too large to screen ({st.st_size} bytes): {path.relative_to(root)}"
        with path.open("rb") as f:
            head = f.read(16)
            if head.startswith(_NATIVE_MAGIC) or head.startswith(_BINARY_ASSET_MAGIC):
                continue
            data = head + f.read()
        for suffix in (".c", ".py"):
            if fingerprint(data, suffix) in upstream:
                return f"built tree contains a Blender 4.3.2 source file: {path.relative_to(root)}"
    return None


def elf_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for p in sorted(root.rglob("*")):
        try:
            if stat.S_ISREG(p.lstat().st_mode):
                with p.open("rb") as f:
                    if f.read(4) == b"\x7fELF":
                        out.append(p)
        except OSError:
            continue
    return out


def _inspect(args: list[str], allow_fail: bool = False) -> str:
    who = {"user": INSPECT_UID, "group": INSPECT_UID, "extra_groups": []} if os.geteuid() == 0 else {}
    try:
        r = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            cwd="/",
            **who,
        )
    except subprocess.TimeoutExpired as e:
        raise Uninspectable(f"{args[0]} timed out on {args[-1]}") from e
    if r.returncode != 0:
        if allow_fail:
            return ""
        raise Uninspectable(f"{args[0]} failed on {args[-1]}: {r.stderr.strip()[:200]}")
    return r.stdout


def _own_libraries(root: Path, programs: list[Path]) -> set[str]:
    names = {p.name for p in root.rglob("*") if p.is_file() or p.is_symlink()}
    for prog in programs:
        dyn = _inspect(["readelf", "-d", "-W", str(prog)], allow_fail=True)
        names.update(re.findall(r"\(SONAME\)\s+[^\[]*\[([^\]]+)\]", dyn))
    return names


def _check_binaries(root: Path, programs: list[Path]) -> str | None:
    own = _own_libraries(root, programs)
    for prog in programs:
        rel = prog.relative_to(root)
        dyn = _inspect(["readelf", "-d", "-W", str(prog)])
        needed = " ".join(
            n
            for n in re.findall(r"\((?:NEEDED|AUXILIARY|FILTER)\)\s+[^\[]*\[([^\]]+)\]", dyn)
            if n not in own
        )
        m = _FORBIDDEN_LIBS.search(needed)
        if m:
            return f"{rel} links forbidden library {m.group(0)}"
        dynsym = _inspect(["nm", "-C", "-D", "--defined-only", str(prog)], allow_fail=True)
        symtab = _inspect(["nm", "-C", "--defined-only", str(prog)], allow_fail=True)
        defined_hits = {m.group(0) for m in _FORBIDDEN_SYMS.finditer(dynsym + "\n" + symtab)}
        if len(defined_hits) >= 2:
            return f"{rel} defines forbidden library symbols {sorted(defined_hits)[:3]}"
        if not symtab.strip() or "no symbols" in symtab:
            # Stripped binary: require >= 2 distinct forbidden symbol names in strings to avoid stray hits.
            text = _inspect(["strings", "-n", "8", str(prog)])
            found = {m.group(0) for m in _FORBIDDEN_SYMS.finditer(text)}
            if len(found) >= 2:
                return f"{rel} contains forbidden library symbols {sorted(found)[:3]}"
    return None


def check_binaries(root: Path, programs: list[Path]) -> str | None:
    """Reject ELF files linking or embedding forbidden 3D libraries (skipped for reference)."""
    if is_reference(root):
        return None
    try:
        return _check_binaries(root, programs)
    except Uninspectable as e:
        return f"cannot screen the build: {e}"

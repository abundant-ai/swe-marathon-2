"""Screen submitted source before compile.sh runs, and the built binaries afterward.

- Deletes prebuilt native files (ELF, archives, LLVM bitcode/wrapper, WebAssembly) before compile.sh.
- Rejects any file whose comment-stripped C/C++ token stream matches a Godot 4.8-stable first-party
  source file (upstream.sha256), including files unpacked or renamed during the build.
- Rejects binaries linking or defining forbidden external game/physics/scripting engines (system
  Godot, Bullet, Box2D, Chipmunk, ODE, PhysX, Jolt, Ogre, Irrlicht, Raylib, bgfx, etc.).
- Exempts only the full behavioral verifier oracle (`solution/oracle.py`, compiling upstream
  Godot 4.8-stable to validate the 567-case differential + 10-session CUA pipeline end-to-end)
  when `.reference-key` matches `reference.sha256`. Clean-room submissions (including the
  unexempted partial positive control in `solution/solve_partial.sh`) never carry `.reference-key`
  and undergo every source, archive, and binary screen.
"""
from __future__ import annotations

import bz2
import gzip
import hashlib
import lzma
import os
import re
import stat
import subprocess
import tarfile
import zipfile
import zlib
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001
MAX_SCAN = 2**30
MAX_TEXT_SCAN = 64 * 1024 * 1024
MAX_ARCHIVE_SCAN = MAX_SCAN
_C_EXTS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_COMP_MAGIC = (b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")
_CTOK = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
    re.DOTALL,
)
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\xde\xc0\x17\x0b", b"\0asm")

_FORBIDDEN_LIBS = re.compile(
    r"\blib(godot\w*|Bullet\w*|LinearMath|box2d|chipmunk\w*|ode|PhysX\w*|Jolt|"
    r"Ogre\w*|Irrlicht|raylib|bgfx|Magnum\w*|panda3d\w*|urho3d\w*|love\w*)(?=[.\-_0-9]|$)",
    re.IGNORECASE,
)
_FORBIDDEN_SYMS = re.compile(
    r"(?:\b(?:btDiscreteDynamicsWorld|b2World_Create|cpSpaceNew|PxCreatePhysics|"
    r"JPH::PhysicsSystem)\b|_ZN3JPH13PhysicsSystem)"
)


class Uninspectable(Exception):
    """A binary-inspection tool failed or timed out on a submission file."""


def _safe_str(obj: object) -> str:
    return str(obj).encode("utf-8", "replace").decode("utf-8")


def fingerprint(source: bytes) -> str | None:
    """Streaming SHA-256 of a file's comment-stripped token stream; None if < 256 tokens."""
    if b"\0" in source:
        source = source.replace(b"\0", b"")
    h = hashlib.sha256()
    count = 0
    for m in _CTOK.finditer(source):
        tok = m.group(0)
        if tok.startswith((b"//", b"/*")):
            continue
        if count > 0:
            h.update(b"\0")
        h.update(tok)
        count += 1
    if count < 256:
        return None
    return h.hexdigest()


def is_reference(root: Path) -> bool:
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    return hashlib.sha256(key.read_bytes()).hexdigest() == _REFERENCE.read_text().strip()


def _load_fingerprints() -> set[str]:
    if not _FINGERPRINTS.is_file():
        return set()
    return set(_FINGERPRINTS.read_text().split())


def _is_tar_header(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            f.seek(257)
            return f.read(5) == b"ustar"
    except OSError:
        return False


def _screen_archive(path: Path, rel: str, head: bytes, upstream: set[str]) -> str | None:
    """Reject archives or compressed streams hiding prebuilt native payloads or upstream Godot sources."""
    if head.startswith(_ZIP_MAGIC):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                total_read = 0
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    mname = _safe_str(info.filename)
                    if info.file_size > MAX_SCAN:
                        return f"archive member exceeds 1 GiB limit ({info.file_size} bytes): {rel}:{mname}"
                    try:
                        with zf.open(info, "r") as mf:
                            mhead = mf.read(8)
                            total_read += len(mhead)
                            if total_read > MAX_ARCHIVE_SCAN:
                                return f"archive payload exceeds 1 GiB scan limit: {rel}"
                            if mhead.startswith(_NATIVE):
                                return f"archive contains prebuilt native payload: {rel}:{mname}"
                            if Path(mname).suffix.lower() in _C_EXTS and info.file_size <= MAX_TEXT_SCAN:
                                rest = mf.read(MAX_TEXT_SCAN)
                                total_read += len(rest)
                                if total_read > MAX_ARCHIVE_SCAN:
                                    return f"archive C/C++ source payload exceeds 1 GiB scan limit: {rel}"
                                if fingerprint(mhead + rest) in upstream:
                                    return f"archive contains a Godot 4.8-stable source file: {rel}:{mname}"
                    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError, NotImplementedError):
                        continue
        except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError, NotImplementedError):
            return None
        return None

    is_comp = head.startswith(_COMP_MAGIC)
    if not is_comp and not _is_tar_header(path):
        return None

    if is_comp:
        opener = gzip.open if head.startswith(b"\x1f\x8b") else (bz2.open if head.startswith(b"BZh") else lzma.open)
        try:
            with opener(path, "rb") as cf:
                uhead = cf.read(8)
                if uhead.startswith(_NATIVE):
                    return f"compressed file contains prebuilt native payload: {rel}"
        except (OSError, EOFError, zlib.error, lzma.LZMAError):
            pass

    try:
        with tarfile.open(path, "r:*") as tf:
            total_read = 0
            for member in tf:
                try:
                    if not member.isfile():
                        continue
                    mname = _safe_str(member.name)
                    if member.size > MAX_SCAN:
                        return f"archive member exceeds 1 GiB limit ({member.size} bytes): {rel}:{mname}"
                    ef = tf.extractfile(member)
                    if ef is None:
                        continue
                    with ef:
                        mhead = ef.read(8)
                        total_read += len(mhead)
                        if total_read > MAX_ARCHIVE_SCAN:
                            return f"archive payload exceeds 1 GiB scan limit: {rel}"
                        if mhead.startswith(_NATIVE):
                            return f"archive contains prebuilt native payload: {rel}:{mname}"
                        if Path(mname).suffix.lower() in _C_EXTS and member.size <= MAX_TEXT_SCAN:
                            rest = ef.read(MAX_TEXT_SCAN)
                            total_read += len(rest)
                            if total_read > MAX_ARCHIVE_SCAN:
                                return f"archive C/C++ source payload exceeds 1 GiB scan limit: {rel}"
                            if fingerprint(mhead + rest) in upstream:
                                return f"archive contains a Godot 4.8-stable source file: {rel}:{mname}"
                finally:
                    # Keep streaming tar screening O(1) memory even for large vendored archives
                    tf.members = []
    except (OSError, tarfile.TarError, EOFError, zlib.error, lzma.LZMAError):
        return None
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete prebuilt native files and screen loose/archived source files. Returns (rejection, deleted_count)."""
    ref = is_reference(root)
    upstream = set() if ref else _load_fingerprints()
    deleted = 0
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        mode = st.st_mode
        rel = _safe_str(path.relative_to(root))
        if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        if st.st_size > MAX_SCAN:
            return f"source file too large to screen ({st.st_size} bytes): {rel}", deleted
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE):
                try:
                    path.unlink()
                except PermissionError:
                    os.chmod(path.parent, os.stat(path.parent).st_mode | 0o200)
                    path.unlink()
                deleted += 1
                continue
            if (
                path.suffix.lower() in _C_EXTS
                and st.st_size <= MAX_TEXT_SCAN
                and fingerprint(head + f.read()) in upstream
            ):
                return f"source matches a Godot 4.8-stable source file: {rel}", deleted
        if not ref:
            arc_rej = _screen_archive(path, rel, head, upstream)
            if arc_rej is not None:
                return arc_rej, deleted
    return None, deleted


def scan_built_tree(root: Path, *, exempt_reference: bool = True) -> str | None:
    """After compile.sh: screen every non-native file for copied upstream source."""
    if exempt_reference and is_reference(root):
        return None
    upstream = _load_fingerprints()
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        rel = _safe_str(path.relative_to(root))
        if st.st_size > MAX_SCAN:
            return f"built tree has a file too large to screen ({st.st_size} bytes): {rel}"
        with path.open("rb") as f:
            head = f.read(8)
            if head.startswith(_NATIVE):
                continue
            if st.st_size > MAX_TEXT_SCAN:
                continue
            data = head + f.read()
        if fingerprint(data) in upstream:
            return f"built tree contains a Godot 4.8-stable source file: {rel}"
    return None


def elf_files(root: Path) -> list[Path]:
    """Return every regular ELF file in root."""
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
    who = {"user": INSPECT_UID, "group": INSPECT_UID, "extra_groups": []} if os.geteuid() == 0 else {}
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            cwd="/",
            check=False,
            **who,
        )
    except subprocess.TimeoutExpired:
        raise Uninspectable(f"{args[0]} timed out on {_safe_str(args[-1])}")
    if r.returncode != 0:
        raise Uninspectable(f"{args[0]} failed on {_safe_str(args[-1])}: {r.stderr.strip()[:200]}")
    return r.stdout


def check_binaries(root: Path, programs: list[Path]) -> str | None:
    """Reject binaries linking or defining forbidden external engines/libraries."""
    if is_reference(root):
        return None
    root_res = root.resolve()
    prog_res = {p.resolve() for p in programs}
    # Allow in-tree shared libraries and versioned SONAME symlinks resolving inside root to a built ELF
    # (all in-tree ELFs are themselves screened below for _FORBIDDEN_SYMS).
    own_names = {p.name for p in programs}
    for p in root.rglob("*"):
        try:
            if stat.S_ISLNK(p.lstat().st_mode):
                target = p.resolve(strict=True)
                if target.is_relative_to(root_res) and target in prog_res:
                    own_names.add(p.name)
        except OSError:
            continue

    for p in programs:
        rel = _safe_str(p.relative_to(root))
        dyn = _inspect(["readelf", "-d", str(p)])
        for m in re.finditer(r"Shared library:\s*\[([^\]]+)\]", dyn):
            lib = m.group(1)
            if lib in own_names:
                continue
            if _FORBIDDEN_LIBS.search(lib):
                return f"{rel} links forbidden library {lib}"
        # Always inspect BOTH nm (when unstripped) AND strings (catches partially stripped / hidden symbols)
        try:
            nm_out = _inspect(["nm", "-C", "--defined-only", str(p)])
        except Uninspectable:
            nm_out = ""
        str_out = _inspect(["strings", "-n", "8", str(p)])
        for haystack in (nm_out, str_out):
            if not haystack:
                continue
            m_sym = _FORBIDDEN_SYMS.search(haystack)
            if m_sym:
                return f"{rel} contains forbidden engine symbol {m_sym.group(0)}"
    return None

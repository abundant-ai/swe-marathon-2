"""Screen submitted source before compile.sh runs, and the built binaries afterward.

- Deletes prebuilt native files (ELF, archives, LLVM bitcode, WebAssembly) before compile.sh.
- Rejects any file whose comment-stripped Rust/C/C++ token stream matches a SolidCraft v0.77.0
  or SolidCore first-party source file (upstream.sha256).
- Rejects Cargo.lock/Cargo.toml or compiled binaries linking/embedding forbidden CAD/B-rep/exchange
  kernels or libraries (solidcore, cadmpeg, OpenCASCADE/OCCT, CGAL, Manifold, Clipper2, truck,
  fornjot, csgrs, Assimp, OpenUSD, STEPcode, libdxfrw, lib3mf, etc.).
- Exempts the upstream oracle only when .reference-key matches reference.sha256.
"""
from __future__ import annotations

import hashlib
import os
import re
import select
import stat
import subprocess
import time
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
INSPECT_UID = 10001
MAX_SCAN = 2**30
MAX_TEXT_SCAN = 64 * 1024 * 1024
_SRC_EXTS = {".rs", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl"}
_TOK = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
    re.DOTALL,
)
_NATIVE = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\xde\xc0\x17\x0b", b"\0asm")

_FORBIDDEN_LIBS = re.compile(
    r"\blib(TK(?:Kernel|Math|Geom|BRep|TopAlgo|BO|Bool|Fillet|Offset|STEP|IGES|Mesh|XSBase)\w*"
    r"|OCCT\w*|opencascade\w*|CGAL\w*|manifold\w*|Clipper2\w*|assimp\w*|3mf\w*"
    r"|dxfrw\w*|stepcore\w*|usd_ms\w*|pxr_\w*)(?=[.\-_0-9]|$)",
    re.IGNORECASE,
)
_FORBIDDEN_CRATES = re.compile(
    r'^\s*name\s*=\s*"(solidcore(?:-[a-z0-9_-]+)?|cadmpeg(?:-[a-z0-9_-]+)?|scx-cadir(?:-[a-z0-9_-]+)?'
    r'|opencascade(?:-sys)?|truck-(?:modeling|topology|geometry|polymesh|stepio|meshalgo|shapeops)'
    r'|fj-(?:core|interop|export|math)|csgrs|manifold-rs|manifold3d|clipper2(?:-sys)?|cgal-sys)"',
    re.MULTILINE,
)
_FORBIDDEN_SYMS = re.compile(
    r"(?:\b(?:BRepPrimAPI_MakeBox|BRepAlgoAPI_Fuse|BRepFilletAPI_MakeFillet|STEPControl_Reader"
    r"|IGESControl_Reader|manifold::Manifold::Boolean|Clipper2Lib::Clipper64"
    r"|solidcore_kernel::|solidcore_ops::|cadmpeg_codec_step::|cadmpeg_codec_iges::)\b)"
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
    for m in _TOK.finditer(source):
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


def _check_cargo_lock_external(txt: str) -> str | None:
    """Parse Cargo.lock [[package]] blocks; reject forbidden crates only when externally sourced."""
    for block in re.split(r"(?m)^\[\[package\]\]\s*$", txt)[1:]:
        m_name = _FORBIDDEN_CRATES.search(block)
        if not m_name:
            continue
        # Only flag packages with an external source (registry+ / git+); local clean-room
        # workspace members have no `source =` line and are screened via token fingerprinting.
        if re.search(r'(?m)^\s*source\s*=\s*"', block):
            return m_name.group(1)
    return None


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete prebuilt native files and screen source/Cargo.lock. Returns (rejection, deleted_count)."""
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
            if not ref and path.name == "Cargo.lock" and st.st_size <= MAX_TEXT_SCAN:
                txt = (head + f.read()).decode("utf-8", errors="replace")
                bad_crate = _check_cargo_lock_external(txt)
                if bad_crate:
                    return f"Cargo.lock depends on forbidden external CAD crate {bad_crate}: {rel}", deleted
                continue
            if (
                not ref
                and path.suffix.lower() in _SRC_EXTS
                and st.st_size <= MAX_TEXT_SCAN
                and fingerprint(head + f.read()) in upstream
            ):
                return f"source matches a SolidCraft 0.77.0 source file: {rel}", deleted
    return None, deleted


def scan_built_tree(root: Path, *, exempt_reference: bool = True) -> str | None:
    """After compile.sh: screen every non-native file for copied upstream source or forbidden Cargo.lock."""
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
        if path.name == "Cargo.lock":
            bad_crate = _check_cargo_lock_external(data.decode("utf-8", errors="replace"))
            if bad_crate:
                return f"built tree Cargo.lock depends on forbidden external CAD crate {bad_crate}: {rel}"
        if path.suffix.lower() in _SRC_EXTS and fingerprint(data) in upstream:
            return f"built tree contains a SolidCraft 0.77.0 source file: {rel}"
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


MAX_INSPECT_BYTES = 64 * 1024 * 1024


def _inspect(args: list[str], *, allow_no_symbols: bool = False) -> str:
    who = {"user": INSPECT_UID, "group": INSPECT_UID, "extra_groups": []} if os.geteuid() == 0 else {}
    proc = subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        cwd="/",
        start_new_session=True,
        **who,
    )
    assert proc.stdout is not None and proc.stderr is not None
    out_fd, err_fd = proc.stdout.fileno(), proc.stderr.fileno()
    os.set_blocking(out_fd, False)
    os.set_blocking(err_fd, False)
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_n = 0
    err_n = 0
    open_fds = {out_fd, err_fd}
    deadline = time.monotonic() + 300.0
    try:
        while open_fds:
            rem = deadline - time.monotonic()
            if rem <= 0.0:
                raise Uninspectable(f"{args[0]} timed out on {_safe_str(args[-1])}")
            ready, _, _ = select.select(list(open_fds), [], [], min(0.25, rem))
            for fd in ready:
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    open_fds.discard(fd)
                    continue
                if fd == out_fd:
                    out_n += len(chunk)
                    if out_n > MAX_INSPECT_BYTES:
                        raise Uninspectable(f"{args[0]} output exceeded {MAX_INSPECT_BYTES} bytes on {_safe_str(args[-1])}")
                    out_chunks.append(chunk)
                else:
                    if err_n < 65536:
                        take = chunk[: 65536 - err_n]
                        err_chunks.append(take)
                        err_n += len(take)
        rem = max(0.05, deadline - time.monotonic())
        try:
            rc = proc.wait(timeout=rem)
        except subprocess.TimeoutExpired:
            raise Uninspectable(f"{args[0]} timed out on {_safe_str(args[-1])}") from None
    except BaseException:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise
    finally:
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
    stderr_txt = b"".join(err_chunks).decode("utf-8", errors="replace")
    if rc != 0:
        if allow_no_symbols and "no symbols" in stderr_txt.lower():
            return ""
        raise Uninspectable(f"{args[0]} failed on {_safe_str(args[-1])}: {stderr_txt.strip()[:200]}")
    return b"".join(out_chunks).decode("utf-8", errors="replace")


def check_binaries(root: Path, programs: list[Path]) -> str | None:
    """Reject binaries linking or embedding forbidden external CAD/B-rep libraries."""
    if is_reference(root):
        return None
    root_res = root.resolve()
    prog_res = {p.resolve() for p in programs}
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
                return f"binary {rel} links forbidden CAD library {lib}"
        for tool_args, allow_empty in (
            (["nm", "-D", "--defined-only", str(p)], True),
            (["strings", "-n", "10", str(p)], False),
        ):
            out = _inspect(tool_args, allow_no_symbols=allow_empty)
            m = _FORBIDDEN_SYMS.search(out)
            if m:
                return f"binary {rel} contains forbidden CAD symbol/string {m.group(0)}"
    return None

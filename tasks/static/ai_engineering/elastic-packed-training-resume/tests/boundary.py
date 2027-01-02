"""Bound native converter execution and keep all protected scoring inputs outside its namespace."""

import base64
import hashlib
import json
import os
import pwd
import stat
import subprocess
from pathlib import Path


class BadCheckpoint(Exception):
    """The candidate delivered an invalid or incomplete portable checkpoint."""


def handover(path: Path, target: Path) -> bool:
    """Require a completed privileged transfer; only an explicit refusal is an unworked submission."""
    data = path.read_bytes()
    if len(data) > 4 * 2**20:
        raise RuntimeError("invalid transfer envelope")
    row = json.loads(data)
    if (
        isinstance(row, dict)
        and row.get("status") == "refused"
        and set(row) == {"status", "reason"}
        and type(row["reason"]) is str
    ):
        return False
    if (
        type(row) is not dict
        or set(row) != {"status", "files"}
        or row["status"] != "complete"
        or type(row["files"]) is not dict
    ):
        raise RuntimeError("invalid transfer")
    files = row["files"]
    if not 1 <= len(files) <= 32 or "recover.py" not in files:
        raise RuntimeError("invalid module inventory")
    total = 0
    for key, value in files.items():
        rel = Path(key)
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or str(rel) != key
            or rel.suffix != ".py"
        ):
            raise RuntimeError("invalid source path")
        h, encoded = value
        data = base64.b64decode(encoded, validate=True)
        total += len(data)
        if total > 2 * 2**20 or hashlib.sha256(data).hexdigest() != h:
            raise RuntimeError("transfer hash mismatch")
        f = target / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(0o444)
    return True


def oom_events() -> tuple[int, int]:
    """Read Linux cgroup v2 memory evidence from the trusted grading environment."""
    values = dict(
        line.split()
        for line in Path("/sys/fs/cgroup/memory.events").read_text().splitlines()
    )
    return int(values["oom"]), int(values["oom_kill"])


def convert(
    source: Path, output: Path, program: Path, size: int, log: Path, limit: float
) -> bool:
    """Launch only the submitted converter in a fresh PID/mount/network namespace.

    The read-only source checkpoint, reference-independent public runtime, installed packages,
    and module tree are the only host binds. A trusted marker distinguishes namespace bootstrap
    from ordinary candidate failure. Cgroup OOM invalidates the evaluation.
    """
    output.mkdir()
    account = pwd.getpwnam("converter")
    os.chown(output, account.pw_uid, account.pw_gid)
    output.chmod(0o700)
    # A private bind source is opened by privileged bubblewrap; its children need read/search.
    for directory, dirs, files in os.walk(source):
        Path(directory).chmod(0o755)
        for f in files:
            (Path(directory) / f).chmod(0o444)
    for directory, dirs, files in os.walk(program):
        Path(directory).chmod(0o755)
    driver = Path(__file__).parent / "bootstrap.py"
    args = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "OMP_NUM_THREADS",
        "1",
        "--setenv",
        "MKL_NUM_THREADS",
        "1",
        "--setenv",
        "OPENBLAS_NUM_THREADS",
        "1",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(source),
        "/source",
        "--bind",
        str(output),
        "/out",
        "--ro-bind",
        str(program),
        "/submission",
        "--ro-bind",
        str(driver),
        "/bootstrap.py",
        "--uid",
        str(account.pw_uid),
        "--gid",
        str(account.pw_gid),
        "--chdir",
        "/tmp",
        "/usr/local/bin/python3",
        "-I",
        "-B",
        "/bootstrap.py",
        str(size),
    ]

    args = [
        "/usr/bin/prlimit",
        "--fsize=268435456:268435456",
        "--core=0:0",
        "--cpu=240:245",
        "--nproc=96:96",
        "--",
        *args,
    ]

    before = oom_events()
    with log.open("xb") as out:
        proc = subprocess.Popen(
            args,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        expired = False
        try:
            try:
                status = proc.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                expired = True
                proc.kill()
                status = proc.wait(5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)
    if oom_events() != before:
        raise RuntimeError("cgroup OOM during checkpoint conversion")
    with log.open("rb") as f:
        if f.readline(256) != b"PACKED-CHECKPOINT-READY-1\n":
            raise RuntimeError("native converter sandbox failed bootstrap")
    return not expired and status == 0


def checked_file(path: Path, max_size: int) -> bytes:
    """Read a bounded ordinary top-level candidate file after its process namespace terminates."""
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise BadCheckpoint("missing target file") from exc
    if not stat.S_ISREG(info.st_mode) or not 0 <= info.st_size <= max_size:
        raise BadCheckpoint("target file type or size")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        return stream.read(max_size + 1)

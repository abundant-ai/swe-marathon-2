"""Run example cases against a goose executable and compare what it prints with the expected outputs.

Each case is written into the same fixed directory, so that paths in an output are the same for every
run, and each run gets new empty directories as its HOME and TMPDIR, a fixed set of environment
variables, and the same resource limits: an 8 MB stack, which is where `goose run` runs a program,
bounds on processes, file size and data, at most MEMORY_LIMIT bytes of memory in use, and at most
DISK_LIMIT bytes and FILES_LIMIT files and directories added to the filesystem that holds /tmp.

The disk and file limits read that filesystem's free figures (statvfs) before and during a run, and
once more after it has ended (a run that ends past a limit fails all the same), so
they hold where those figures track what the run writes: a filesystem of the run's own with a
fixed inode table (ext4, a sized tmpfs). Where the file count moves with free space (XFS, APFS)
the file limit is skipped; where the figures are fixed or missing (a tmpfs without a size) neither
limit can fire; on a filesystem other writers share, others' writes count too. The per-file size
limit (RLIMIT_FSIZE) holds everywhere.

usage: python3 <this file> check <program> <cases.json> <outputs.json> [-v]
       python3 <this file> modes <directory>

A case passes when the program's exit code and the bytes of its standard output equal the expected
ones, and, for a case run with --bce-lines, the lines of its standard error that start with
"bce-line:" (the report) equal the expected report; the outputs file holds standard output as text,
invalid UTF-8 as surrogate escapes, and a report as text the same way. The report is taken from the
whole of standard error, however much else is written there (RLIMIT_FSIZE bounds it). A run that
prints more than OUTPUT_LIMIT bytes of standard output, or of report lines, fails with that limit as
its outcome. `goose check` and `goose format --check` write nothing, as their documentation says: such
a run passes only if the case's files, and the directory that holds them, are as they were when it
started, times included (read_only, snapshot). Where the runner
cannot read those files itself, before or after the run, nothing was seen to change: the case is
marked "setup", as one whose workspace could not be made, and is not counted as failed.

Where the program runs, the directory it is deployed from belongs to another user, and each file
and directory in it has the permissions deployed_mode() gives: its own, less group's and others'
write permission and the set-user-id, set-group-id and sticky bits, with group and others given the
read and execute permissions its owner has (0640 becomes 0644, 0700 becomes 0755, 0444 stays 0444).
`modes` lists each entry under a directory whose permissions that changes.

The process limit counts every process and thread of the user a run starts as. Root starts each run
as a user of its own, so RLIMIT_NPROC bounds the run alone; a user's own shell has other processes
of that user, so there the run's limit is set to those it finds plus RLIMIT_NPROC's value, which
leaves the run the same number of processes and threads of its own.
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORKSPACE = Path("/tmp/goose-case")
HOME = Path("/tmp/goose-home")  # HOME and TMPDIR of a run, new and empty for each
TEMP = Path("/tmp/goose-tmp")
CASE_SEC = 2
OUTPUT_LIMIT = 1_000_000  # bytes of standard output read at most; more fails the run
REPORT_LIMIT = OUTPUT_LIMIT  # bytes of report lines kept at most; more fails the run
MEMORY_LIMIT = (
    4 << 30
)  # bytes of memory in use (resident, and shared memory) by a run's processes at most
DISK_LIMIT = 1 << 30  # bytes a run takes from the filesystem holding /tmp, at most
FILES_LIMIT = 100_000  # files and directories a run adds to it, at most
LIMITS = {
    resource.RLIMIT_STACK: 8
    << 20,  # `goose run` runs the program on the main thread's stack
    resource.RLIMIT_NPROC: 512,  # processes and threads of the user running the case
    resource.RLIMIT_FSIZE: 256 << 20,
    # Writable private mappings: goose reserves 2 GB of address space per data stack (MAP_NORESERVE,
    # counted here) and takes smaller stacks where refused, so the bound is high; memory in use is
    # bounded by MEMORY_LIMIT instead.
    resource.RLIMIT_DATA: 256 << 30,
    resource.RLIMIT_CORE: 0,
}
ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
    "NO_COLOR": "1",
    "TERM": "dumb",
    "GOOSE_PROGRESS": "plain",
}
ENCODING = ("utf-8", "surrogateescape")
REPORT_OPTION = (
    "--bce-lines"  # a case with this option is also compared on its report (report())
)
REPORT_PREFIX = b"bce-line:"
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


# The launcher a prefixed run goes through: once the prefix has set everything up and started it, it writes LAUNCHED
# on the pipe whose write end it was given, closes it, and hands over to the program with env (execvp, as the prefix
# itself would, so a script without an interpreter line runs the same way). A program that then cannot be executed is the
# program's own failure (env's 126 or 127), never the runner's.
LAUNCH = ("/bin/bash", "-c")
LAUNCH_SCRIPT = 'printf R >&{fd} && exec {fd}>&- && exec /usr/bin/env -- "$@"'
LAUNCHED = b"R"


def read_only(case: dict) -> bool:
    """Whether a case runs `goose check` or `goose format --check`, which write nothing (their documentation says
    so): such a case must leave its files as they are."""
    words = [arg for arg in case["argv"] if not arg.startswith("-")]
    return bool(words) and (
        words[0] == "check" or (words[0] == "format" and "--check" in case["argv"])
    )


def snapshot(top: Path) -> dict | None:
    """`top` itself and every entry under it, links never followed: its type, mode, and modification
    and change times (ns), and a file's size and sha256 or a link's target, so that a rewrite with
    the same bytes still shows. A `top` that is gone, or is no longer a directory, is
    noted as that and not walked, so a run that removes or replaces its workspace shows as a
    change. None where what is there cannot be read: the runner's own failure, not a change."""
    try:
        info = os.lstat(top)
    except FileNotFoundError:
        return {".": ("missing",)}
    except OSError:
        return None
    found = {
        ".": (
            stat.S_IFMT(info.st_mode),
            stat.S_IMODE(info.st_mode),
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    }
    if not stat.S_ISDIR(info.st_mode):
        return found
    try:
        pending = [top]
        while pending:
            root = pending.pop()
            with os.scandir(root) as entries:
                names = [entry.name for entry in entries]
            for name in names:
                path = root / name
                info = os.lstat(path)
                item = (
                    stat.S_IFMT(info.st_mode),
                    stat.S_IMODE(info.st_mode),
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                )
                if stat.S_ISREG(info.st_mode):
                    digest = hashlib.sha256()
                    with open(path, "rb") as handle:
                        while chunk := handle.read(1 << 20):
                            digest.update(chunk)
                    item += (info.st_size, digest.hexdigest())
                elif stat.S_ISLNK(info.st_mode):
                    item += (os.readlink(path),)
                elif stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                found[str(path.relative_to(top))] = item
    except OSError:
        return None
    return found


def deployed_mode(mode: int) -> int:
    """The permission bits of a file or directory of mode `mode` once deployed (see above)."""
    mode = stat.S_IMODE(mode) & 0o755
    shared = (mode >> 6) & 0o5
    return mode | shared << 3 | shared


def mode_changes(top: Path) -> list[tuple[str, int, int]]:
    """Each file and directory under `top` (links not followed) whose permissions deployment
    changes: its path, its mode and its deployed mode."""
    changes = []
    for root, directories, files in os.walk(top):
        for name in sorted(directories + files):
            path = Path(root, name)
            info = os.lstat(path)
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                continue
            mode = stat.S_IMODE(info.st_mode)
            if deployed_mode(mode) != mode:
                changes.append((str(path.relative_to(top)), mode, deployed_mode(mode)))
    return changes


def own_tasks() -> int:
    """The processes and threads of this process's user, this one included, as /proc lists them
    (what RLIMIT_NPROC counts); -1 where /proc cannot tell."""
    uid, count = os.getuid(), 0
    try:
        entries = [entry for entry in os.listdir("/proc") if entry.isdigit()]
    except OSError:
        return -1
    for pid in entries:
        try:
            if os.stat(f"/proc/{pid}").st_uid == uid:
                count += len(os.listdir(f"/proc/{pid}/task"))
        except OSError:
            continue
    return count


def limit() -> None:
    """In a child about to run a case: the resource limits, the same for every run, and the first
    claim on the out-of-memory killer. Started by root, the run's user has no other process, and
    the process count holds as it is; in a user's own shell, the user's other processes and threads
    are added to it, so that the run has as many of its own (none added where /proc cannot tell)."""
    for which, value in LIMITS.items():
        if which == resource.RLIMIT_NPROC and os.geteuid() != 0:
            others = own_tasks() - 1
            if others < 0:
                continue
            value += others
        try:
            resource.setrlimit(which, (value, value))
        except (
            ValueError,
            OSError,
        ):  # a hard limit below the value, or a platform maximum (macOS's data size)
            _, hard = resource.getrlimit(which)
            try:
                resource.setrlimit(
                    which,
                    (
                        hard
                        if hard != resource.RLIM_INFINITY and 0 <= hard < value
                        else value,
                        hard,
                    ),
                )
            except (ValueError, OSError):
                pass
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass


def remove_path(path: Path) -> None:
    """Remove whatever is at `path` without following a symbolic link: a directory with everything
    under it, however deep (rm -rf), anything else by itself.

    Raises:
        OSError: It is still there.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        os.unlink(path)
        return
    try:
        subprocess.run(
            ["rm", "-rf", "--", str(path)],
            capture_output=True,
            timeout=120,
            check=False,
        )
    except subprocess.SubprocessError as exc:
        raise OSError(f"rm: {type(exc).__name__}") from exc
    if os.path.lexists(path):
        raise OSError(f"{path} could not be removed")


def clear_workspace() -> None:
    """Remove whatever is at the workspace, HOME and TMPDIR paths."""
    for path in (WORKSPACE, HOME, TEMP):
        remove_path(path)


def prepare(case: dict, owner: tuple[int, int] | None) -> None:
    """A new workspace holding the case's files and a new empty HOME and TMPDIR, all owned by
    `owner` (user and group ids) where given.

    Raises:
        OSError: The workspace could not be made; nothing of the case has run.
    """
    clear_workspace()
    for path in (WORKSPACE, HOME, TEMP):
        path.mkdir(parents=True)
    for name, text in case["files"].items():
        target = WORKSPACE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if owner:
        for top in (WORKSPACE, HOME, TEMP):
            for root, directories, files in os.walk(top):
                for name in directories + files:
                    os.lchown(os.path.join(root, name), *owner)
            os.lchown(top, *owner)


def disk_free(path: Path = WORKSPACE.parent) -> tuple[int, int, int]:
    """The bytes and the files (inodes) free on the filesystem holding `path`, and its total of
    files; -1 for a figure it does not report (no size, no inode table)."""
    try:
        info = os.statvfs(path)
    except AttributeError:  # No statvfs API here. A failed trusted read must reach evaluation error handling.
        return -1, -1, -1
    return (
        info.f_bavail * info.f_frsize if info.f_blocks else -1,
        info.f_favail if info.f_files else -1,
        info.f_files if info.f_files else -1,
    )


def over_limit(group: int, uid: int | None, free: tuple[int, int, int]) -> str | None:
    """What limit a run is past, given what was free on /tmp's filesystem when it started. The
    file count counts only where the filesystem's total of files stayed the same (it moves with
    free space on XFS and APFS)."""
    if memory_in_use(group, uid) > MEMORY_LIMIT:
        return "memory limit"
    return final_footprint(free)


def final_footprint(free: tuple[int, int, int]) -> str | None:
    """The disk or file limit a run's durable footprint passes once it has ended, given what was free
    on /tmp's filesystem when it started (over_limit's figures, without the memory of processes that
    are gone): a run may not end past a limit between two of over_limit's samples and still pass."""
    now = disk_free()
    if free[0] >= 0 and now[0] >= 0 and free[0] - now[0] > DISK_LIMIT:
        return "disk limit"
    if (
        free[1] >= 0
        and now[1] >= 0
        and free[2] == now[2]
        and free[1] - now[1] > FILES_LIMIT
    ):
        return "file limit"
    return None


def memory_in_use(group: int, uid: int | None) -> int:
    """The memory a run's processes use: the resident memory of those of user `uid` where given,
    with the shared memory segments that user owns or created, else of those of process group
    `group`; 0 where /proc cannot tell."""
    total = 0
    if uid is not None:
        try:
            header, *rows = Path("/proc/sysvipc/shm").read_text().splitlines()
            columns = header.split()
            for row in rows:
                values = dict(zip(columns, row.split()))
                if str(uid) in (
                    values.get("uid"),
                    values.get("cuid"),
                ):  # cuid: no IPC_SET changes it
                    total += int(values.get("rss", values.get("size", "0")))
        except (OSError, ValueError):
            pass
    try:
        entries = [entry for entry in os.listdir("/proc") if entry.isdigit()]
    except OSError:
        return total
    for pid in entries:
        try:
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
            if (
                (os.stat(f"/proc/{pid}").st_uid != uid)
                if uid is not None
                else int(fields[2]) != group
            ):
                continue
            total += int(fields[21]) * PAGE
        except (OSError, IndexError, ValueError):
            continue
    return total


def read_output(
    proc: subprocess.Popen,
    data: bytes,
    deadline: float,
    uid: int | None,
    free: tuple[int, int, int],
) -> tuple[bytes, str | None]:
    """Feed `data` to the program's standard input and read its standard output until it closes
    it. Returns what was read and None, or what stopped the reading: "timeout" at the deadline,
    "output limit" past OUTPUT_LIMIT bytes, or a limit `over_limit` names."""
    chunks, size = [], 0
    pending = memoryview(data)
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        if pending:
            os.set_blocking(proc.stdin.fileno(), False)
            selector.register(proc.stdin, selectors.EVENT_WRITE)
        else:
            proc.stdin.close()
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                return b"", "timeout"
            problem = over_limit(proc.pid, uid, free)
            if problem:
                return b"", problem
            for key, _ in selector.select(min(left, 0.05)):
                if key.fileobj is proc.stdin:
                    try:
                        pending = pending[
                            os.write(proc.stdin.fileno(), pending[:65536]) :
                        ]
                    except BlockingIOError:
                        continue
                    except OSError:  # the program closed its input
                        pending = pending[:0]
                    if not pending:
                        selector.unregister(proc.stdin)
                        proc.stdin.close()
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    selector.unregister(proc.stdout)
                    continue
                size += len(chunk)
                if size > OUTPUT_LIMIT:
                    return b"", "output limit"
                chunks.append(chunk)
    return b"".join(chunks), None


def scan_report(stream, limit: int = REPORT_LIMIT) -> str | None:
    """The report (as report() gives it) of everything left in `stream`, read a line at a time and at
    most 1 MB at a time, so that no more than that and the report itself is held at once; None where
    the report's lines pass `limit` bytes."""
    kept, size = [], 0
    while line := stream.readline(1 << 20):
        report_line = line.startswith(REPORT_PREFIX)
        while not line.endswith(b"\n"):  # the rest of a line longer than one read
            more = stream.readline(1 << 20)
            if not more:
                break
            line = line + more if report_line else more
            if report_line and len(line) > limit:
                return None
        if report_line:
            size += len(line)
            if size > limit:
                return None
            kept.append(line)
    return b"".join(kept).decode(*ENCODING)


def stop(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.wait()


def run_case(
    program: list[str],
    case: dict,
    prefix: list[str] | None = None,
    owner: tuple[int, int] | None = None,
    keep_stderr: bool = False,
    env: dict | None = None,
    preexec=None,
) -> dict:
    """Run one case: its exit code, its standard output as bytes, how long it took and the CPU time
    it used, with `keep_stderr` the first 64 KB of its standard error, and for a case run with
    REPORT_OPTION its report (scan_report: the whole of standard error read). `env` adds environment
    variables and `preexec` replaces `limit` in the child. A case that cannot be set up or started,
    runs past CASE_SEC, prints more than OUTPUT_LIMIT bytes, has a report of more than REPORT_LIMIT
    bytes or passes a limit of `over_limit` has no exit code and an "error" instead. "setup" marks an
    error of the runner's own, which says nothing of the program: its workspace could not be made
    or, for a read-only command, read before or after the run; or, started through `prefix`, the
    prefix itself could not be started, or ended without starting the program. Through a prefix the
    program is started by a launcher (LAUNCH) that writes one byte on a pipe of its own just before
    it hands over to the program, after everything the prefix sets up has succeeded: a run whose pipe
    holds no byte never started the program, whatever its exit status, and is the runner's failure."""
    try:
        prepare(case, owner)
    except OSError as exc:
        return {
            "exit": None,
            "stdout": None,
            "error": f"workspace: {type(exc).__name__}",
            "setup": True,
            "seconds": 0.0,
            "cpu": 0.0,
        }
    reported = REPORT_OPTION in case["argv"]
    files_before = snapshot(WORKSPACE) if read_only(case) else None
    if (
        read_only(case) and files_before is None
    ):  # the runner's own read, before anything ran
        return {
            "exit": None,
            "stdout": None,
            "error": "workspace: its files could not be read before the run",
            "setup": True,
            "seconds": 0.0,
            "cpu": 0.0,
        }
    errors = tempfile.TemporaryFile() if keep_stderr or reported else None  # noqa: SIM115 - The stream stays open for the owning process.
    ready = (
        os.pipe() if prefix else None
    )  # the launcher's byte: the prefix has started the program
    command = program + case["argv"]
    if ready:
        command = list(prefix) + [
            *LAUNCH,
            LAUNCH_SCRIPT.format(fd=ready[1]),
            "goose",
            *command,
        ]
    free = disk_free()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            command,
            cwd=WORKSPACE,
            env=dict(ENV, HOME=str(HOME), TMPDIR=str(TEMP), **(env or {})),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors or subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=preexec or limit,  # noqa: PLW1509 - Install child limits before the command starts.
            pass_fds=(ready[1],) if ready else (),
        )
    except (OSError, subprocess.SubprocessError):
        if errors:
            errors.close()
        if ready:
            os.close(ready[0])
            os.close(ready[1])
        return {
            "exit": None,
            "stdout": None,
            "error": "could not start",
            "setup": bool(prefix),
            "seconds": 0.0,
            "cpu": 0.0,
        }
    if ready:
        os.close(ready[1])
    deadline = started + CASE_SEC
    try:
        uid = owner[0] if owner else None
        out, problem = read_output(
            proc, (case["stdin"] or "").encode("utf-8"), deadline, uid, free
        )
        while (
            problem is None and proc.poll() is None
        ):  # output closed: the limits hold to the end
            problem = (
                "timeout"
                if time.monotonic() > deadline
                else over_limit(proc.pid, uid, free)
            )
            if problem is None:
                time.sleep(0.02)
        if (
            problem is None
        ):  # what the run leaves behind, once it has ended, holds to the limits too
            problem = final_footprint(free)
    finally:
        if proc.returncode is None:
            stop(proc)
        for stream in (proc.stdin, proc.stdout):
            if not stream.closed:
                stream.close()
    seconds = round(time.monotonic() - started, 4)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 4)
    if ready:
        try:
            launched = os.read(ready[0], 16) == LAUNCHED
        except OSError:
            launched = False
        finally:
            os.close(ready[0])
        if (
            not launched
        ):  # the prefix ended, or was stopped, before it started the program
            if errors:
                errors.close()
            return {
                "exit": None,
                "stdout": None,
                "error": f"launcher: the prefix did not start the program (status {proc.returncode})",
                "setup": True,
                "seconds": seconds,
                "cpu": cpu,
            }
    stderr, found = b"", None
    if errors:
        errors.seek(0)
        stderr = errors.read(OUTPUT_LIMIT if reported else 1 << 16)
        if reported and problem is None:
            errors.seek(0)
            found = scan_report(errors)
            if found is None:
                problem = "report limit"
        errors.close()
    if problem:
        return {
            "exit": None,
            "stdout": None,
            "error": problem,
            "seconds": seconds,
            "cpu": cpu,
            "stderr": stderr,
        }
    done = {
        "exit": proc.returncode,
        "stdout": out,
        "seconds": seconds,
        "cpu": cpu,
        "stderr": stderr,
    }
    if reported:
        done["report"] = found
    if read_only(case):
        files_after = snapshot(WORKSPACE)
        if (
            files_after is None
        ):  # the runner's own read failed: nothing was seen to change
            return dict(
                done,
                exit=None,
                stdout=None,
                error="workspace: its files could not be read back after the run",
                setup=True,
            )
        done["files_changed"] = files_after != files_before
    return done


def report(stderr: bytes | None) -> str:
    """The report lines of a standard error (those starting with REPORT_PREFIX), as text, each with
    the terminator it was printed with: lines end at LF only, and a last line printed without one
    stays without one, so a report must match the expected one byte for byte."""
    parts = (stderr or b"").split(b"\n")
    lines = [part + b"\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    return b"".join(line for line in lines if line.startswith(REPORT_PREFIX)).decode(
        *ENCODING
    )


def report_of(got: dict) -> str:
    """A run's report: the one run_case took from the whole of standard error, else the report of
    the standard error kept."""
    return got["report"] if got.get("report") is not None else report(got.get("stderr"))


def matches(got: dict, want: dict) -> bool:
    """A run printed the expected answer: the same exit code and the same bytes on standard output,
    where the answer has a report, the same report, and for a read-only command, its files as they
    were."""
    return (
        got["exit"] is not None
        and got["exit"] == want["exit"]
        and got["stdout"] == want["stdout"].encode(*ENCODING)
        and ("report" not in want or report_of(got) == want["report"])
        and not got.get("files_changed")
    )


def main() -> None:
    """Compare a program with the expected outputs of every case, or list what deployment changes
    in a directory's permissions."""
    if len(sys.argv) == 3 and sys.argv[1] == "modes":
        for path, mode, deployed in mode_changes(Path(sys.argv[2])):
            print(f"{path}: {mode:04o} -> {deployed:04o}")
        return
    if len(sys.argv) < 5 or sys.argv[1] != "check":
        raise SystemExit(__doc__)
    program, cases_path, expected_path = sys.argv[2:5]
    cases = json.loads(Path(cases_path).read_text(encoding="utf-8"))["cases"]
    expected = json.loads(Path(expected_path).read_text(encoding="utf-8"))
    passed = 0
    for case in cases:
        got, want = run_case([program], case), expected[case["id"]]
        ok = matches(got, want)
        passed += ok
        if not ok and "-v" in sys.argv:
            print(
                f"FAIL {case['id']}: goose {' '.join(case['argv'])} (exit {got['exit']}, expected {want['exit']})"
            )
    clear_workspace()
    print(f"{passed} of {len(cases)} cases pass")


if __name__ == "__main__":
    main()

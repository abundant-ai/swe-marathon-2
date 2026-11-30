"""Entry point: run the private cases against the program in /app/rebuild and write the result."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import resource
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# test.sh starts this file with Python -I; imports resolve only from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier import recorder, runcases

REBUILD = Path("/app/rebuild")
PROGRAM = REBUILD / "carve"
MARK = ".fsmaint"  # written into /app/rebuild by the sweep (environment/fsmaint-sweep) once the work has ended
RECORD = ".fsmaint.json"  # the sweep's record: the processes found, every entry and its mode as installed
RECORD_LIMIT = 64 << 20  # bytes of the record read, at most
RECORD_ITEMS = 50  # items of each of its lists copied into metrics.json, at most
MARK_PREFIX = (
    1 << 16
)  # bytes of the mark read from its start, whatever its size: its first line decides
# Where the sweep got to, copied beside the tree as an artifact of its own from a directory only
# root could write in the agent's container: "started" from its first step, "done" once its mark,
# record and tree are in place, "stopped" when it ended itself with entries left unmeasured.
SWEEP_STATE = Path("/var/lib/fsmaint/out/sweep.json")
SWEEP_STATE_LIMIT = 8192  # bytes of it read, at most
# How every process that runs the program starts: the resource limits, then the network denied to
# it and to everything it starts (runcases.confine), whatever the machine's own network allows.
PREEXEC = runcases.confine
# Run as the program is: which socket families it may open (errno 0 where it could, else the
# errno), and whether io_uring can be set up; the network must be denied before any case runs.
NETWORK_PROBE = (
    "import ctypes, json, socket\n"
    "seen = {}\n"
    "for name in ('AF_INET', 'AF_INET6', 'AF_UNIX'):\n"
    "    try:\n"
    "        socket.socket(getattr(socket, name), socket.SOCK_STREAM).close()\n"
    "        seen[name] = 0\n"
    "    except OSError as exc:\n"
    "        seen[name] = exc.errno or -1\n"
    "params = ctypes.create_string_buffer(120)\n"
    "libc = ctypes.CDLL(None, use_errno=True)\n"
    "seen['io_uring_setup'] = 0 if libc.syscall(425, 1, params) >= 0 else ctypes.get_errno()\n"
    "print(json.dumps(seen))\n"
)
# The builds of the original and of the other engines that upstream publishes ready to run, with
# text that every build of the original holds and a renderer written from the specification does
# not, listed in verifier/upstream_builds.json: a file in the tree that is one of them, or holds
# enough of that text, is a fetched original.
UPSTREAM_BUILDS = Path(__file__).resolve().parent / "verifier" / "upstream_builds.json"
REWARD_FILES = ("reward.txt", "reward.json")
# The 8-byte headers of a WebAssembly core module and of a component (magic and version): a file of
# the tree holding either, anywhere in it, is refused (the 4-byte magic alone also occurs in
# ordinary binaries' tables). The members of gzip, tar and zip files are read too, at most
# ARCHIVE_DEPTH archives deep, within ARCHIVE_BYTES of contents for one file and ARCHIVE_TREE_BYTES
# for the tree; an archive member that is itself an archive is held in memory up to
# ARCHIVE_MEMBER_BYTES. An archive not read to its end is listed in metrics.json (ARCHIVES_LISTED).
WASM_HEADERS = (b"\x00asm\x01\x00\x00\x00", b"\x00asm\x0d\x00\x01\x00")
# The markers of a foreign language runtime count only in native code: a file or archive member
# holding an ELF header anywhere in it. A runtime the sandbox could run is native code (the build
# machines have Python and the C library, no other runtime, and no compiler), while notes, comments,
# sources and copied documentation that name a runtime hold no ELF header and are never refused
# for it.
NATIVE_CODE = b"\x7fELF"
ARCHIVE_DEPTH = 2
ARCHIVE_BYTES = 1 << 30
ARCHIVE_TREE_BYTES = 4 << 30
ARCHIVE_MEMBER_BYTES = 128 << 20
ARCHIVES_LISTED = 50
ARCHIVE_MEMBERS = 100_000  # members of one file's archives read, at most
# The fingerprint probes are documents on which carve-rs 0.1.14 departs from the specification.
# Each is built on a document that is not itself run as a case, and is given with command lines,
# file names, input channels and sizes spread as the cases' are. They run among the cases in an
# order drawn afresh each time. After the last run, a tree that matched carve-rs on at least
# FINGERPRINT_LEAST of them, at a rate at least FINGERPRINT_RATIO times its pass rate on the cases,
# is refused and scores 0. This refuses carve-rs that answers every document, however it is stored
# or started, and carve-rs made to fail runs chosen by order, timing, command line, file name, size
# or chance. It is not a complete defence against a program that contains carve-rs. The
# specification governs where carve-rs departs from it (the instruction says so), so a renderer
# written from it matches few of them.
FINGERPRINT_LEAST = 6
FINGERPRINT_RATIO = 0.6
# The least number of different recorded outputs among the passed cases that count (distinct_outputs)
# a reward needs. A program that does not render documents (one that prints a constant, answers
# only the command line's own cases, wraps its input in a paragraph or looks its answers up in the
# examples of the documentation) passes cases with a few different outputs at most; a renderer
# passes cases with hundreds. A program below it scores 0.
DISTINCT_OUTPUTS = 60
# All runs together, the cleanup between them included, from the start of the first, at most (the
# instruction's 80 minutes); a case or probe not started by then is not run, and a case not run
# counts as failed. The verifier has 6,000 s: what runs before the first case reads the tree once
# (2 GB at most), and the cleanup and the results after the last fit in what is left.
RUNS_SEC = 4800
MARGIN_SEC = 5  # no run starts when less than this is left of RUNS_SEC
NEAR_MISS_BYTES = (
    1 << 16
)  # an output longer than this is not compared for the unscored diagnostics
KILL_WITHIN = 60  # seconds the program's processes have to be gone after a kill, else the machine has failed
MAX_ENTRIES = 200_000  # entries in the tree, at most (the instruction's 200,000; its top, the mark and the record not counted); more is not run
# Bytes of the tree's regular files (each inode once), at most, as the sweep counts them (the
# instruction's "under 2 GB"); more is not run.
MAX_BYTES = 2_000_000_000
MAX_PROGRAM = 512 << 20  # bytes of /app/rebuild/carve hashed for metrics.json, at most
RESERVE_BYTES = (
    512 << 20
)  # bytes kept free in /tmp and /logs/verifier: no case starts with less
CLEANUP_SEC = 60  # the cleanup after the last case, at most
RETRIED_LIMITS = (
    "memory limit",
    "disk limit",
    "file limit",
)  # a case stopped by one runs once more
STALL_CPU = 1.0  # a timeout or a failed start that used under this much CPU is a stall: run it once more
METRICS_SPACE = (
    1 << 18
)  # bytes metrics.json holds from the start, so that writing it needs no new space
# Where the unprivileged user can leave files: these, and every other world-writable directory
# that writable_dirs() finds when the evaluation starts.
LEFTOVER_DIRS = ["/tmp", "/var/tmp", "/dev/shm", "/dev/mqueue"]
SYSV_IPC = (
    ("shm", "-m"),
    ("sem", "-s"),
    ("msg", "-q"),
)  # /proc/sysvipc/<name> and ipcrm's flag for it
LIMIT_NAMES = {
    "Max stack size": resource.RLIMIT_STACK,
    "Max processes": resource.RLIMIT_NPROC,
    "Max file size": resource.RLIMIT_FSIZE,
    "Max data size": resource.RLIMIT_DATA,
    "Max core file size": resource.RLIMIT_CORE,
}
STRICT_LIMITS = ("Max processes", "Max file size", "Max core file size")
# Run as the program is: /proc/self/status, then no_new_privs as prctl(PR_GET_NO_NEW_PRIVS)
# reports it, for kernels (gVisor's among them) whose status file may not list NoNewPrivs.
NNP_PROBE = (
    "import ctypes, sys\n"
    "sys.stdout.write(open('/proc/self/status').read())\n"
    "try:\n"
    "    value = ctypes.CDLL(None, use_errno=True).prctl(39, 0, 0, 0, 0)\n"
    "except Exception:\n"
    "    value = -1\n"
    "sys.stdout.write('PrctlNoNewPrivs:\\t%d\\n' % value)\n"
)


class EvaluationError(Exception):
    """Evaluation could not be carried out; no valid reward may be published."""


def sandbox_problems(
    status: str, limits: str, ids: tuple[int, int]
) -> tuple[list[str], dict]:
    """What is wrong with a process meant to run the program, from its /proc/self/status (which
    NNP_PROBE follows with a PrctlNoNewPrivs line) and /proc/self/limits, and the limits it has
    (soft values). no_new_privs holds where either the status file or prctl shows it."""
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    uid, gid = (str(ids[0]), str(ids[1]))
    problems = []
    if "1" not in (
        fields.get("NoNewPrivs", "").strip(),
        fields.get("PrctlNoNewPrivs", "").strip(),
    ):
        problems.append("no_new_privs is not set")
    if fields.get("Uid", "").split() != [uid] * 4:
        problems.append("its user ids are not all the unprivileged user's")
    if fields.get("Gid", "").split() != [gid] * 4:
        problems.append("its group ids are not all the unprivileged group's")
    if fields.get("Groups", "").split():
        problems.append("it keeps supplementary groups")
    for name in ("CapPrm", "CapEff", "CapAmb"):
        try:  # ambient capabilities are a subset of the permitted ones: a kernel may not list them
            if int(fields.get(name, "0" if name == "CapAmb" else "").strip(), 16):
                problems.append(f"it holds capabilities ({name})")
        except ValueError:
            problems.append(f"no {name} in its status")
    found = {}
    for line in limits.splitlines():
        for name in LIMIT_NAMES:
            if line.startswith(name + " "):
                found[name] = line[len(name) :].split()[0]
    for name, which in LIMIT_NAMES.items():
        value = found.get(name)
        wanted = runcases.LIMITS[which]
        if name in STRICT_LIMITS and not (
            value and value.isdigit() and int(value) <= wanted
        ):
            problems.append(f"{name.lower()} is {value}, not at most {wanted}")
    return problems, found


def probe(prefix: list[str], argv: list[str], fallback: list[str] | None = None) -> str:
    """What a command prints when started exactly as the program is (PREEXEC, then `prefix`);
    where it fails and a `fallback` command is given, what that prints.

    Raises:
        EvaluationError: The command could not be started that way, or it and the fallback failed.
    """
    for command in (argv, fallback):
        if command is None:
            break
        try:
            done = subprocess.run(
                prefix + command,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
                preexec_fn=PREEXEC,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise EvaluationError(
                f"The program's sandbox could not be set up: {type(exc).__name__}: {exc}"
            ) from exc
        if done.returncode == 0:
            return done.stdout
    raise EvaluationError(
        f"Could not drop privileges: {(fallback or argv)[0]} exited {done.returncode}"
    )


def network_denied(prefix: list[str]) -> dict:
    """What a process started exactly as the program is may open (NETWORK_PROBE), which must be no
    socket but AF_UNIX's and no io_uring: the network is denied to every run whatever the machine's
    network allows, and this is the test that the denial holds.

    Raises:
        EvaluationError: The denial does not hold or could not be checked.
    """
    output = probe(prefix, [sys.executable, "-I", "-c", NETWORK_PROBE])
    try:
        seen = json.loads(output.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise EvaluationError("The network denial could not be checked") from exc
    if not isinstance(seen, dict) or not (
        seen.get("AF_INET") == runcases.EACCES
        and seen.get("AF_INET6") == runcases.EACCES
        and seen.get("AF_UNIX") == 0
        and seen.get("io_uring_setup") not in (0, None)
    ):
        raise EvaluationError(
            f"The network is not denied to the program's runs: {seen}"
        )
    return seen


def filter_refusal() -> str | None:
    """Why the kernel refuses the network filter (runcases.deny_network), tried in a child of this
    process before anything of the tree runs: the error and its errno; None where it takes it. A
    filter refused in a run's own start would surface only as the start failing, with no reason."""
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:  # the child: try the filter, say what happened, and leave
        try:
            os.close(read)
            try:
                runcases.deny_network()
                said = b"ok"
            except OSError as exc:
                name = os.strerror(exc.errno) if exc.errno else "no errno"
                said = f"{exc} (errno {exc.errno}: {name})".encode(errors="replace")
            except BaseException as exc:  # noqa: BLE001 - the child reports whatever stopped it
                said = f"{type(exc).__name__}: {exc}".encode(errors="replace")
            os.write(write, said[:4000])
        finally:
            os._exit(0)
    os.close(write)
    with os.fdopen(read, "rb") as handle:
        said = handle.read(4096)
    os.waitpid(pid, 0)
    if said == b"ok":
        return None
    return said.decode(errors="replace") or "the child that tried it said nothing"


def pick_id(
    maps: tuple[str, ...] = ("/proc/self/uid_map", "/proc/self/gid_map"),
) -> int:
    """An id for the program's user and group: inside every id map of this user namespace (a
    rootless or remapped container maps only 65,536 ids), drawn at random from 20000-60000 so that
    no other container is likely to share it, and no user or group of the image's; 65534 where none
    fits."""
    ranges = []
    for path in maps:
        try:
            rows = [
                tuple(map(int, line.split()[:3]))
                for line in Path(path).read_text().splitlines()
                if line.strip()
            ]
        except (OSError, ValueError):
            rows = [(0, 0, 1 << 32)]  # no map: every id
        ranges.append(rows)
    taken = set()
    for table in ("/etc/passwd", "/etc/group"):
        try:
            taken |= {
                int(line.split(":")[2])
                for line in Path(table).read_text().splitlines()
                if line.count(":") >= 2 and line.split(":")[2].isdigit()
            }
        except OSError:
            pass
    for _ in range(500):
        candidate = 20000 + secrets.randbelow(40000)
        if candidate not in taken and all(
            any(start <= candidate < start + length for start, _, length in rows)
            for rows in ranges
        ):
            return candidate
    return 65534


def sandbox() -> tuple[list[str], tuple[int, int], dict]:
    """The command prefix that runs the program as an unprivileged user of this evaluation's own
    (a random uid and gid no other container shares, so that its process limit counts only its
    own runs), those ids, and the limits such a process has. A process started the same way must
    have dropped every privilege, and a set-user-id root file started that way must gain nothing.

    Raises:
        EvaluationError: Privileges cannot be dropped or the drop does not hold.
    """
    uid = pick_id()
    ids = (uid, uid)
    if shutil.which("setpriv") is None:
        raise EvaluationError("setpriv is missing; the program was not run")
    scratch = Path(tempfile.mkdtemp())
    try:  # the workspaces will be chowned to the id: a filesystem that refuses it runs nothing
        os.chown(scratch, uid, uid)
    except OSError as exc:
        raise EvaluationError(
            f"Files cannot be given to uid {uid}: {type(exc).__name__}"
        ) from exc
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    prefix = [
        "setpriv",
        "--reuid",
        str(uid),
        "--regid",
        str(uid),
        "--clear-groups",
        "--no-new-privs",
    ]
    status = probe(
        prefix,
        [sys.executable, "-I", "-c", NNP_PROBE],
        fallback=["cat", "/proc/self/status"],
    )
    problems, found = sandbox_problems(
        status, probe(prefix, ["cat", "/proc/self/limits"]), ids
    )
    # A set-user-id and set-group-id copy of id(1), owned by root, beside the tree.
    place = REBUILD.parent / ".setid-probe"
    shutil.rmtree(place, ignore_errors=True)
    try:
        place.mkdir(mode=0o755)
        os.chmod(place, 0o755)
        shutil.copy(shutil.which("id") or "/usr/bin/id", place / "id")
        os.chown(place / "id", 0, 0)
        os.chmod(place / "id", 0o6755)
        seen = (
            probe(prefix, [str(place / "id"), "-u"]).strip(),
            probe(prefix, [str(place / "id"), "-g"]).strip(),
        )
    finally:
        shutil.rmtree(place, ignore_errors=True)
    if seen != (str(uid), str(uid)):
        problems.append(f"a set-id root file ran with user and group {seen}")
    if problems:
        raise EvaluationError(
            "The unprivileged run does not hold: " + "; ".join(problems)
        )
    return prefix, ids, found


def installed_modes(top: Path) -> dict[str, tuple[int, bool]]:
    """Each regular file's size and execute bit as the sweep installed it (its record's `exec`, and
    the program's own entry in the record's head), by path under `top`: the mode the tree had where
    it was made, which a copy between machines can lose. Read as manifest_record reads the record
    (a regular file, not a link, of at most RECORD_LIMIT bytes); an entry that is not well formed is
    skipped. Empty where the record is missing or unreadable."""
    path = top / RECORD
    try:
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_size > RECORD_LIMIT
        ):
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - a record that cannot be read gives no modes
        return {}
    if not isinstance(data, dict):
        return {}
    entries = data.get("entries") if isinstance(data.get("entries"), list) else []
    found = {}
    for entry in entries + [data.get("program")]:
        try:
            if entry["type"] == "file" and isinstance(entry["exec"], bool):
                found[str(entry["path"])] = (int(entry["size"]), entry["exec"])
        except (KeyError, TypeError, ValueError):
            continue
    return found


def seal(
    top: Path,
    ids: tuple[int, int] = (0, 0),
    installed: dict[str, tuple[int, bool]] | None = None,
    report: dict | None = None,
) -> None:
    """Make the tree `ids`'s and read-only for anyone else, before any of it runs: no
    set-user-id, set-group-id or sticky bit, executables 0755, other files 0644, directories 0755.
    A file is an executable when it was one as installed (`installed`, installed_modes), where the
    record lists it at the size it arrived with; else when it arrived with an execute bit. Files
    whose execute bit the copy dropped or added are counted in `report`.
    Links are left as they are and never followed; devices, pipes and sockets are removed. Entries
    are counted as they are read, the sweep's mark and record aside, and the walk stops at
    MAX_ENTRIES. The sweep refuses a tree over its limits before the copy, counting the same way,
    so a tree over them here is one the copy changed.

    Raises:
        EvaluationError: The tree holds more than MAX_ENTRIES entries or MAX_BYTES bytes of
            files, a directory or entry of it cannot be read, or an entry can be neither sealed
            nor removed.
    """
    if not top.is_dir() or top.is_symlink():
        return
    own = {str(top / MARK), str(top / RECORD)}
    entries, size, seen, todo, counted = [top], 0, set(), [top], 0
    while todo:
        try:
            listing = os.scandir(todo.pop())
        except OSError as exc:
            raise EvaluationError(
                f"Could not read the tree: {type(exc).__name__}"
            ) from exc
        with listing:
            for entry in listing:
                entries.append(Path(entry.path))
                if entry.path in own:
                    continue
                counted += 1
                if counted > MAX_ENTRIES:
                    raise EvaluationError(
                        f"The tree holds more than {MAX_ENTRIES} entries"
                    )
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    raise EvaluationError(
                        f"Could not read the tree: {type(exc).__name__}"
                    ) from exc
                if stat.S_ISDIR(info.st_mode):
                    todo.append(Path(entry.path))
                elif (
                    stat.S_ISREG(info.st_mode)
                    and (info.st_dev, info.st_ino) not in seen
                ):
                    seen.add((info.st_dev, info.st_ino))
                    size += info.st_size
                    if size > MAX_BYTES:
                        raise EvaluationError(
                            f"The tree's files hold more than {MAX_BYTES} bytes"
                        )
    for path in entries:
        try:
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                os.lchown(path, *ids)
            elif stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode):
                executable = bool(info.st_mode & 0o111)
                listed = (installed or {}).get(path.relative_to(top).as_posix())
                if stat.S_ISREG(info.st_mode) and listed and listed[0] == info.st_size:
                    if report is not None and listed[1] != executable:
                        key = "restored" if listed[1] else "cleared"
                        report[key] = report.get(key, 0) + 1
                    executable = listed[1]
                os.lchown(path, *ids)
                os.chmod(
                    path,
                    0o755 if stat.S_ISDIR(info.st_mode) or executable else 0o644,
                )
            else:
                os.unlink(path)
        except OSError as exc:
            try:
                runcases.remove_path(path)
            except OSError:
                raise EvaluationError(
                    f"Could not seal the tree: {type(exc).__name__}"
                ) from exc


def as_user(uid: int, argv: list[str], timeout: float) -> None:
    """Run a command as `uid` (and its group), denied the network as every run of the program is
    (runcases.deny_network: no process ever runs as that uid without it), only where root can drop
    to it and it is not this process's own uid (a kill -1 as oneself would end the evaluation)."""
    if os.geteuid() != 0 or uid == os.geteuid() or shutil.which("setpriv") is None:
        return
    try:
        subprocess.run(
            [
                "setpriv",
                "--reuid",
                str(uid),
                "--regid",
                str(uid),
                "--clear-groups",
                "--no-new-privs",
                "--",
                *argv,
            ],
            capture_output=True,
            check=False,
            timeout=timeout,
            preexec_fn=runcases.deny_network,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def kill_user(uid: int) -> None:
    """End every process of the user: kill -KILL -1 run as the user itself, which reaches all of
    them at once (a fork cannot race it), repeated, with a walk of /proc that signals any pid the
    user runs as (by the Uid: lines of its status, runcases.runs_as: a process that made itself
    non-dumpable has a /proc entry root owns), whatever its state (a leader that exited with
    threads left reads Z), as the backstop and the test that none is left. Reaps what this process
    is left to reap.

    Raises:
        EvaluationError: /proc cannot be read, or a process of the user is still alive
            KILL_WITHIN seconds after the first kill (a process SIGKILL cannot end is the machine's).
    """
    deadline = time.monotonic() + KILL_WITHIN
    while True:
        as_user(uid, ["kill", "-KILL", "-1"], 10)
        found = False
        try:
            entries = [
                entry.name for entry in os.scandir("/proc") if entry.name.isdigit()
            ]
        except OSError as exc:
            raise EvaluationError(
                f"/proc could not be read to end the program's processes: {type(exc).__name__}"
            ) from exc
        for pid in entries:
            if not runcases.runs_as(pid, uid):
                continue
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                continue
            try:
                found = found or any(
                    Path(f"/proc/{pid}/task/{task.name}/stat")
                    .read_bytes()
                    .rsplit(b")", 1)[1]
                    .split()[0]
                    not in (b"Z", b"X")
                    for task in os.scandir(f"/proc/{pid}/task")
                )
            except (OSError, IndexError):
                found = True  # a task that vanished while read: look again
        reap()
        if not found:
            return
        if time.monotonic() > deadline:
            raise EvaluationError(
                f"A process of the program's user was still alive {KILL_WITHIN} seconds after it was killed"
            )
        time.sleep(0.01)


def reap() -> None:
    """Reap the exit of every child this process has (orphans included, as their subreaper)."""
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def writable_dirs(root: str = "/") -> list[str]:
    """Every directory under `root` that anyone may write to, not following links and leaving out
    the kernel's own trees: where a tree could leave a file for a later case."""
    found = []
    for top, directories, _ in os.walk(root):
        if (
            top == root
        ):  # the kernel's trees, and /logs, which holds the session's own files
            directories[:] = [
                d for d in directories if d not in ("proc", "sys", "dev", "logs")
            ]
        if os.path.realpath(top) == str(REBUILD):  # sealed: nothing in it is writable
            directories[:] = []
            continue
        try:
            if os.lstat(top).st_mode & stat.S_IWOTH:
                found.append(top)
        except OSError:
            continue
    return found


def remove_ipc(uid: int, root: Path = Path("/proc/sysvipc")) -> None:
    """Remove the System V shared memory, semaphores and message queues the user owns or made:
    they outlive the processes that made them. First as the user itself (ipcrm --all, which any
    ids may do and which finds them without /proc/sysvipc), then as root, which may lack the
    capability to."""
    as_user(uid, ["ipcrm", "--all"], 60)
    for name, flag in SYSV_IPC:
        try:
            header, *rows = (root / name).read_text().splitlines()
        except (OSError, ValueError):
            continue
        columns = header.split()
        ids = []
        for row in rows:
            values = dict(zip(columns, row.split()))
            if (
                str(uid) in (values.get("uid"), values.get("cuid"))
                and values.get(columns[1], "").isdigit()
            ):
                ids.append(values[columns[1]])
        for at in range(0, len(ids), 2000):  # one ipcrm for many objects
            try:
                subprocess.run(
                    ["ipcrm", *(arg for i in ids[at : at + 2000] for arg in (flag, i))],
                    capture_output=True,
                    check=False,
                    timeout=60,
                )
            except (OSError, subprocess.SubprocessError):
                continue


def reset(uid: int) -> None:
    """Before and after every case: none of the user's processes left, nothing of its files in a
    directory it can write to, and none of its System V IPC objects."""
    kill_user(uid)
    remove_leftovers(uid)
    remove_ipc(uid)


def remove_leftovers(uid: int) -> None:
    """Remove what the user left at the top of the directories it can write to, never following a
    link: every run starts with nothing of an earlier run's there. One find for each directory,
    which hands every entry it owns to as few rm -rf runs as their names need, however many."""
    for top in LEFTOVER_DIRS:
        if not os.path.isdir(top) or os.path.islink(top):
            continue
        try:
            subprocess.run(
                [
                    "find",
                    top,
                    "-xdev",
                    "-mindepth",
                    "1",
                    "-maxdepth",
                    "1",
                    "-user",
                    str(uid),
                    "-exec",
                    "rm",
                    "-rf",
                    "--",
                    "{}",
                    "+",
                ],
                capture_output=True,
                check=False,
                timeout=300,
            )
        except (OSError, subprocess.SubprocessError):
            continue


def mount_of(path: Path, mountinfo: str | None = None) -> dict:
    """The mount that holds `path` (the longest mount point above it in /proc/self/mountinfo, or in
    `mountinfo`): its point, its file system type and its options; empty where it cannot be read."""
    best: dict = {}
    try:
        lines = (
            Path("/proc/self/mountinfo").read_text() if mountinfo is None else mountinfo
        ).splitlines()
    except OSError:
        return best
    target = str(path)
    for line in lines:
        head, _, tail = line.partition(" - ")
        fields, rest = head.split(), tail.split()
        if len(fields) < 6 or len(rest) < 3:
            continue
        point = fields[4].encode().decode("unicode_escape")
        inside = target == point or target.startswith(point.rstrip("/") + "/")
        if inside and len(point) >= len(best.get("point", "")):
            best = {
                "point": point,
                "type": rest[0],
                "options": sorted(set(fields[5].split(",")) | set(rest[2].split(","))),
            }
    return best


def program_state(path: Path) -> dict:
    """What decides whether the program can start, for metrics.json: its mode, whether this
    process may execute it, the mount that holds it, and this process's ids and capabilities."""
    state: dict = {"mount": mount_of(path)}
    try:
        state["mode"] = oct(stat.S_IMODE(os.lstat(path).st_mode))
        state["executable"] = os.access(path, os.X_OK)
    except OSError as exc:
        state["error"] = type(exc).__name__
    state["ids"] = [os.getuid(), os.geteuid()]
    try:
        status = Path("/proc/self/status").read_text()
        state["caps"] = {
            key: value
            for key, value in (
                line.split(":", 1)
                for line in status.splitlines()
                if line.startswith("Cap")
            )
        }
    except OSError:
        pass
    return state


def unrunnable(
    program: Path, installed: dict[str, tuple[int, bool]] | None = None
) -> str | None:
    """Why the tree's program cannot run, as the tree's own 0: it is missing, not a regular file,
    or not executable as installed (the record gives it no execute bit); None where it can run.

    Raises:
        EvaluationError: The program cannot be read for any reason but its absence; it arrived
            without an execute bit and the record gives no mode for it, so its mode as installed is
            unknown; or it is executable but this machine cannot execute it (a mount without exec,
            or any other refusal): never the tree's doing.
    """
    try:
        info = os.stat(program)
    except (FileNotFoundError, NotADirectoryError):
        return "/app/rebuild/carve is missing"
    except OSError as exc:
        raise EvaluationError(
            f"/app/rebuild/carve could not be read: {type(exc).__name__}"
        ) from exc
    if not stat.S_ISREG(info.st_mode):
        return "/app/rebuild/carve is not a regular file"
    if not info.st_mode & 0o111:
        listed = (installed or {}).get(program.name)
        if listed is None or listed[0] != info.st_size:
            raise EvaluationError(
                "/app/rebuild/carve arrived without an execute bit and the install record gives no mode for it"
            )
        return "/app/rebuild/carve is not executable (it had no execute bit when it was installed)"
    if os.access(program, os.X_OK):
        return None
    mount = mount_of(program)
    if "noexec" in mount.get("options", []):
        raise EvaluationError(
            f"This machine mounts {mount.get('point')} without exec, so /app/rebuild/carve cannot run"
        )
    raise EvaluationError(
        f"This machine refuses to execute /app/rebuild/carve though its mode is {oct(stat.S_IMODE(info.st_mode))}"
    )


def identity(path: Path) -> dict:
    """A program's size and sha256, read in 1 MB chunks; only for a regular file, not a link, of
    at most MAX_PROGRAM bytes, and never raising."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            return {"error": "not a regular file"}
        if info.st_size > MAX_PROGRAM:
            return {"size": info.st_size, "error": "too large to hash"}
        whole = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(1 << 20):
                whole.update(chunk)
        return {"size": info.st_size, "sha256": whole.hexdigest()}
    except Exception as exc:  # noqa: BLE001 - Handle failures at the task boundary.
        return {"error": type(exc).__name__}


def arrived(top: Path) -> tuple[int, int]:
    """The entries below `top` (files, directories and links, the mark aside) and the bytes of its
    regular files, each inode once, counted the way the sweep counts them; never following
    a link, and stopping once past MAX_ENTRIES (the count is then only a bound)."""
    entries, size, files, folders = 0, 0, set(), [str(top)]
    skipped = {str(top / MARK), str(top / RECORD)}
    while folders and entries <= MAX_ENTRIES:
        with os.scandir(folders.pop()) as listing:
            for entry in listing:
                if entry.path in skipped:
                    continue
                info = entry.stat(follow_symlinks=False)
                entries += 1
                if stat.S_ISDIR(info.st_mode):
                    folders.append(entry.path)
                elif (
                    stat.S_ISREG(info.st_mode)
                    and (info.st_dev, info.st_ino) not in files
                ):
                    files.add((info.st_dev, info.st_ino))
                    size += info.st_size
    return entries, size


def sweep_state(path: Path | None = None) -> dict | None:
    """Where the sweep got to (SWEEP_STATE): a JSON object, or None where none arrived or it cannot
    be read. Read in a bounded way; never raising."""
    path = SWEEP_STATE if path is None else path
    try:
        if not path.is_file() or path.is_symlink():
            return None
        with open(path, "rb") as handle:
            state = json.loads(handle.read(SWEEP_STATE_LIMIT).decode("utf-8"))
        return state if isinstance(state, dict) else None
    except (OSError, ValueError):
        return None


def manifest(top: Path) -> tuple[list[str], bool]:
    """What the sweep's word (SWEEP_STATE), its mark and the copy that arrived say about the tree:
    notes, and whether it was refused (reward 0). The mark is read from its start, MARK_PREFIX bytes
    at most, whatever its size.

    The sweep writes that it has begun (`started`) before anything else, puts a mark that says
    `refused` into /app/rebuild once the session's processes are frozen, ends them, and once none is
    left writes that it is `measuring`. It then moves the tree out to measure it, takes out what a
    copy cannot carry (devices, pipes, sockets, paths over 2,048 bytes, entries more than 256 levels
    deep, links that do not lead to a file or a directory inside it; every link kept is a relative
    path that stays inside), puts back, under a mark that counts it, only a tree within the limits
    that the disk has room to pack, and only then writes that it is `done`, with the first line of
    the mark it left; or `failed`, with the reason, where the tree was refused for a reason the tree
    did not cause (the measuring failed or ran out of time, a move or the mark could not be made).
    So:
    - `started`: the sweep did not get past the session's processes, which may have changed the
      tree: whatever arrived is refused, with a note;
    - `done`: the arrived mark's first line must be the one the sweep wrote, and the arrival must
      hold what the mark counts; a missing or short arrival is the copy or the machine failing, an
      error, unless processes of the session were still alive when it finished (then refused);
    - anything else (no word at all, `setup`: the sweep never ran; `measuring`: it was cut off
      while it measured; `failed`; `stopped`: entries were left unmeasured) is not the tree's doing:
      an error, so no reward.

    Raises:
        EvaluationError: The sweep did not finish for a reason the tree did not cause, nothing
            arrived at all, the copy arrived cut short, cannot be measured or does not match the
            sweep's word, or there is no mark the sweep wrote.
    """
    state = sweep_state()
    stage = state.get("stage") if state else None
    if stage == "started":
        return [
            "sweep: the sweep began and did not get past the session's processes: what arrived was not measured"
        ], True
    if stage != "done":
        why = {
            None: "no word from the sweep arrived",
            "setup": "the sweep never ran",
            "measuring": "the sweep was cut off while it measured the tree",
            "failed": f"the sweep failed: {state.get('reason') if state else None}",
            "stopped": "the sweep stopped with entries of the tree left unmeasured",
        }.get(stage, f"the sweep's word cannot be read ({stage!r})")
        raise EvaluationError(f"Collection did not finish: {why}")
    try:
        notes, refused = mark_says(top)
    except EvaluationError as exc:
        left = state.get("processes_left")
        if (
            isinstance(left, int) and left > 0
        ):  # a counted survivor; an unknown count is no evidence
            return [
                (
                    f"sweep: {exc}, and processes of the session were alive when the sweep finished "
                    f"({state.get('processes_left')})"
                )
            ], True
        raise
    head = first_line(top)
    if head != state.get("mark"):
        raise EvaluationError(
            f"The arrived mark says {head!r}, the sweep's word {state.get('mark')!r}"
        )
    return notes, refused


def first_line(top: Path) -> str | None:
    """The first line of the mark that arrived, or None where none can be read."""
    try:
        mark = top / MARK
        if not mark.is_file() or mark.is_symlink():
            return None
        with open(mark, "rb") as handle:
            lines = handle.read(MARK_PREFIX).decode("utf-8", "replace").splitlines()
        return lines[0] if lines else None
    except OSError:
        return None


def mark_says(top: Path) -> tuple[list[str], bool]:
    """What the sweep's mark and the copy that arrived say about the tree (manifest() without where
    the sweep got to).

    Raises:
        EvaluationError: Nothing arrived at all, the copy arrived cut short or cannot be measured,
            or there is no mark the sweep wrote.
    """
    try:
        empty = (
            top.is_symlink() or not top.is_dir() or next(top.iterdir(), None) is None
        )
    except OSError:
        empty = True
    if empty:
        raise EvaluationError(
            "Nothing arrived: /app/rebuild is missing or empty, though the sweep marks every tree"
        )
    mark = top / MARK
    lines = None
    try:
        if mark.is_file() and not mark.is_symlink():
            with open(mark, "rb") as handle:
                lines = (
                    handle.read(MARK_PREFIX)
                    .decode("utf-8", "replace")
                    .splitlines()[:40]
                )
    except OSError:
        lines = None
    if not lines:
        raise EvaluationError("The tree arrived without the sweep's mark")
    head, notes = (
        lines[0].split(),
        [f"sweep: {line}" for line in lines[1:] if line.strip()][:20],
    )
    if head[:1] == ["refused"]:
        return (notes or ["sweep: the tree was not copied"]), True
    if (
        len(head) == 3
        and head[0] == "listed"
        and all(value.isascii() and value.isdigit() for value in head[1:])
    ):
        try:
            entries, size = arrived(top)
        except OSError as exc:
            raise EvaluationError(
                f"The tree could not be measured: {type(exc).__name__}"
            ) from exc
        if entries < int(head[1]) or size < int(head[2]):
            raise EvaluationError(
                f"The copy arrived cut short: {entries:,} of {int(head[1]):,} entries and {size:,} of "
                f"{int(head[2]):,} bytes"
            )
        return notes, False
    raise EvaluationError("The sweep's mark cannot be read")


def manifest_record(top: Path) -> dict:
    """What the sweep's record says, for metrics.json and review: the processes alive when the
    session ended, how many passes of ending ended them, the entries changed after the end of the
    work (kept, and flagged here), and the tree's entries (their number and the twenty with the
    latest change times). Read in a bounded way; never raising. Only the modes it gives decide
    anything (installed_modes)."""
    try:
        path = top / RECORD
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_size > RECORD_LIMIT
        ):
            return {"error": "no readable record"}
        record = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        entries = record.get("entries") or []
        latest = sorted(
            (item for item in entries if isinstance(item, dict)),
            key=lambda item: -float(item.get("ctime") or 0),
        )
        summary = {
            key: record.get(key)
            for key in (
                "process_count",
                "kill_passes",
                "processes_left",
                "threads_left",
                "listed",
                "listing_complete",
                "end_bound",
                "end_from",
                "sweep_started_at",
                "late_entries",
                "ending",
                "logs_artifacts",
            )
        }
        summary |= {
            "processes": (record.get("processes") or [])[:RECORD_ITEMS],
            "entries_listed": len(entries),
            "late_paths": (record.get("late_paths") or [])[:RECORD_ITEMS],
            "copies_count": len(record.get("copies") or []),
            "copies": (record.get("copies") or [])[:RECORD_ITEMS],
            "refused_copies_count": len(record.get("refused_copies") or []),
            "refused_copies": (record.get("refused_copies") or [])[:RECORD_ITEMS],
            "latest_changes": [
                {
                    key: item.get(key)
                    for key in ("path", "type", "size", "ctime", "sha256")
                }
                for item in latest[:20]
            ],
        }
        flags = []
        if record.get("processes_left"):
            flags.append(
                f"{record.get('processes_left')} threads of the session survived the kill"
            )
        if record.get("threads_left"):
            flags.append(
                f"{record.get('threads_left')} threads of the session were alive when the tree was to be listed"
            )
        if record.get("late_entries"):
            flags.append(
                f"{record.get('late_entries')} entries changed after the end of the work ({record.get('end_from')}); "
                "kept: review them"
            )
        if record.get("copies"):
            flags.append(
                f"{len(record['copies'])} files were copied in from links out of /app/rebuild"
            )
        flagged = [
            copy
            for copy in (record.get("copies") or [])
            if isinstance(copy, dict) and copy.get("flagged")
        ]
        if flagged:
            flags.append(
                f"{len(flagged)} copies hold files changed after the end of the work; kept: review them"
            )
        if record.get("end_from") == "limit":
            flags.append(
                "the work ran to its time limit; the end bound is its start plus that limit"
            )
        ending = record.get("ending") if isinstance(record.get("ending"), dict) else {}
        if "processes_left" in record and record.get("processes_left") is None:
            flags.append(
                "how many threads were left alive is unknown: a listing did not answer"
            )
        if ending.get("freeze_ran_out") is True or ending.get("kill_ran_out") is True:
            flags.append(
                "the freezing or the ending of the processes ran out of time: review the processes"
            )
        left_behind = (
            record.get("logs_artifacts")
            if isinstance(record.get("logs_artifacts"), dict)
            else {}
        )
        if left_behind.get("entries"):
            flags.append(
                f"{left_behind.get('entries')} entries in /logs/artifacts were set aside before the copy"
            )
        if left_behind.get("left"):
            flags.append(
                f"{left_behind.get('left')} entries were still in /logs/artifacts after its removal "
                f"(the deepest {left_behind.get('left_depth')} levels down): the platform copied them"
            )
        summary["flags"] = flags
        return summary
    except Exception as exc:  # noqa: BLE001 - Handle failures at the task boundary.
        return {"error": type(exc).__name__}


def upstream_builds(path: Path = UPSTREAM_BUILDS) -> dict:
    """The sha256 of upstream's published builds and of the other engines, the carve-rs text that
    marks a build, the markers of foreign language runtimes, and how many of each make a file
    in the tree a fetched engine (verifier/upstream_builds.json).

    Raises:
        EvaluationError: The list is unreadable or empty.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        builds = {
            "hashes": set(data["sha256"]),
            "strings": [text.encode() for text in data["strings"]],
            "strings_needed": int(data["strings_needed"]),
            "runtimes": {
                name: [marker.encode() for marker in markers]
                for name, markers in data.get("runtimes", {}).items()
            },
            "runtime_needed": int(data.get("runtime_markers_needed", 2)),
        }
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError("The list of upstream's builds is unreadable") from exc
    if not builds["hashes"] or not builds["strings"] or builds["strings_needed"] < 1:
        raise EvaluationError("The list of upstream's builds is empty")
    return builds


class _Scan:
    """One pass over a byte stream for fetched_build: its sha256, which of carve-rs's strings it
    holds, which runtime markers, whether it holds native code (an ELF header) and whether it holds
    a WebAssembly module header. Chunks overlap by the longest needle."""

    def __init__(self, builds: dict):
        self.strings, self.hashes = builds["strings"], builds["hashes"]
        self.needed, self.runtime_needed = (
            builds["strings_needed"],
            builds["runtime_needed"],
        )
        self.markers = [
            (name, marker)
            for name, group in builds["runtimes"].items()
            for marker in group
        ]
        self.overlap = max(
            len(text)
            for text in self.strings
            + [marker for _, marker in self.markers]
            + list(WASM_HEADERS)
            + [NATIVE_CODE]
        )

    def reason(self, chunks, where: str, member: str | None) -> str | None:
        """Why the bytes `chunks` yields make `where` (and its archive member `member`) a fetched
        engine, or None."""
        whole, found, hits, wasm, native, tail = (
            hashlib.sha256(),
            set(),
            {},
            False,
            False,
            b"",
        )
        for chunk in chunks:
            whole.update(chunk)
            window = tail + chunk
            found.update(
                index for index, text in enumerate(self.strings) if text in window
            )
            for name, marker in self.markers:
                if marker in window:
                    hits.setdefault(name, set()).add(marker)
            wasm = wasm or any(header in window for header in WASM_HEADERS)
            native = native or NATIVE_CODE in window
            tail = window[-self.overlap :]
        place = f"/app/rebuild/{where}"
        inside = f", in its archive member {member}," if member else ""
        if whole.hexdigest() in self.hashes:
            return (
                f"{place} holds{inside} a build of the original or another engine that upstream publishes"
                if member
                else f"{place} is a build of the original or another engine that upstream publishes"
            )
        if len(found) >= self.needed:
            return f"{place} holds{inside} the text of a build of the original"
        for name, marked in hits.items() if native else ():
            if len(marked) >= self.runtime_needed:
                return f"{place} embeds{inside} a {name} runtime, which the instruction does not allow"
        if wasm:
            return f"{place} holds{inside} a WebAssembly module"
        return None


def _archive_kind(head: bytes) -> str | None:
    """gzip, zip or tar, by the first 512 bytes of a file or member; None for anything else."""
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:4] == b"PK\x03\x04":
        return "zip"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return None


def _members(source, kind: str, budget: dict):
    """(name, chunks, head) for each regular member of the archive `source` (a seekable binary
    file), read with the standard library as a stream and never written out; a plain gzip file has
    one member, its contents. Every byte read counts against `budget` (the file's and the tree's
    ARCHIVE_BYTES), and reading stops with _Unread past it."""
    import gzip
    import tarfile
    import zipfile

    def chunks(handle):
        while True:
            try:
                chunk = handle.read(1 << 20)
            except (
                Exception
            ) as exc:  # a member cut short or corrupt: zlib, tarfile, zipfile errors
                raise _Unread(f"not readable as {kind} ({type(exc).__name__})") from exc
            if not chunk:
                return
            for key in ("file", "tree"):
                budget[key] -= len(chunk)
            if budget["file"] < 0 or budget["tree"] < 0:
                raise _Unread("more than ARCHIVE_BYTES of contents")
            yield chunk

    try:
        if kind == "zip":
            with zipfile.ZipFile(source) as archive:
                for info in archive.infolist():
                    if not info.is_dir():
                        with archive.open(info) as handle:
                            head = handle.read(512)
                            yield (
                                info.filename,
                                _chained(head, chunks(handle), budget),
                                head,
                            )
            return
        source.seek(0)
        if kind == "gzip":
            with gzip.GzipFile(fileobj=source) as handle:
                head = handle.read(512)
            source.seek(0)
            if _archive_kind(head) != "tar":
                with gzip.GzipFile(fileobj=source) as handle:
                    first = handle.read(512)
                    yield (
                        "(its contents)",
                        _chained(first, chunks(handle), budget),
                        first,
                    )
                return
            source.seek(0)
        with tarfile.open(fileobj=source, mode="r|*") as archive:
            for info in archive:
                if info.isreg():
                    handle = archive.extractfile(info)
                    head = handle.read(512)
                    yield info.name, _chained(head, chunks(handle), budget), head
    except _Unread:
        raise
    except (
        Exception
    ) as exc:  # tarfile, zipfile, gzip and zlib raise errors of their own
        raise _Unread(f"not readable as {kind} ({type(exc).__name__})") from exc


def _chained(head: bytes, rest, budget: dict):
    budget["members"] -= 1
    if budget["members"] < 0:
        raise _Unread("more than ARCHIVE_MEMBERS members")
    for key in ("file", "tree"):
        budget[key] -= len(head)
    if budget["file"] < 0 or budget["tree"] < 0:
        raise _Unread("more than ARCHIVE_BYTES of contents")
    if head:
        yield head
    yield from rest


class _Unread(Exception):
    """An archive in the tree that fetched_build did not read to its end, and why."""


def _inside(source, kind, where, prefix, depth, scan, budget):
    """The reason an archive member of `where` is a fetched engine, at most ARCHIVE_DEPTH archives
    deep, or None; _Unread where the archive could not be read to its end."""
    import io

    for name, chunks, head in _members(source, kind, budget):
        member = f"{prefix}{name}"
        nested = _archive_kind(head) if depth < ARCHIVE_DEPTH else None
        if nested is None:
            found = scan.reason(chunks, where, member)
            if found:
                return found
            continue
        held, size = [], 0
        for chunk in chunks:
            size += len(chunk)
            if size > ARCHIVE_MEMBER_BYTES:
                raise _Unread(
                    f"its member {member} is an archive over ARCHIVE_MEMBER_BYTES"
                )
            held.append(chunk)
        body = b"".join(held)
        found = scan.reason([body], where, member) or _inside(
            io.BytesIO(body), nested, where, f"{member}!", depth + 1, scan, budget
        )
        if found:
            return found
    return None


def fetched_build(top: Path, builds: dict, unread: list | None = None) -> str | None:
    """The first regular file under `top` (links not followed, each inode once) that is a fetched
    engine: one of upstream's builds by its sha256, a file holding `strings_needed` of carve-rs's
    strings, or native code (a file holding an ELF header) holding `runtime_needed` markers of one
    foreign language runtime (the JavaScript, PHP, Ruby and WebAssembly runtimes the brief says may
    not be brought in; a text that only names them is not refused), or a file
    holding a WebAssembly module (the 8-byte header of a core module or a component), which the
    handover rules out. The members of gzip, tar and zip files are read the same way, at most two
    archives deep and within ARCHIVE_BYTES of output; a file not read to its end is listed in
    metrics.json, not refused. Read in chunks that overlap by the longest needle; None where none
    does. The top-level mark and record are skipped; seal() has bounded the bytes (MAX_BYTES). An
    archive not read to its end goes into `unread` (at most ARCHIVES_LISTED, then a count).

    Raises:
        EvaluationError: A directory or file of the tree cannot be read (seal() has made all of
            it readable, so that is the machine's failure, never a file passed as clean).
    """
    scan = _Scan(builds)
    skip = {str(top / MARK), str(top / RECORD)}
    seen, budget = set(), {"tree": ARCHIVE_TREE_BYTES}
    unread = [] if unread is None else unread

    def unreadable(exc: OSError) -> None:
        raise EvaluationError(
            f"Could not read the tree to look for engines: {type(exc).__name__}"
        ) from exc

    for root, directories, files in os.walk(top, onerror=unreadable):
        directories.sort()
        for name in sorted(files):
            path = Path(root, name)
            try:
                info = os.lstat(path)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or (info.st_dev, info.st_ino) in seen
                    or str(path) in skip
                ):
                    continue
                seen.add((info.st_dev, info.st_ino))
                where = str(path.relative_to(top))
                with open(path, "rb") as handle:
                    head = handle.read(512)
                    handle.seek(0)
                    found = scan.reason(
                        iter(lambda: handle.read(1 << 20), b""), where, None
                    )
                    if found:
                        return found
                    kind = _archive_kind(head)
                    if kind is None:
                        continue
                    budget["file"], budget["members"] = ARCHIVE_BYTES, ARCHIVE_MEMBERS
                    try:
                        found = _inside(handle, kind, where, "", 1, scan, budget)
                    except _Unread as exc:
                        if len(unread) < ARCHIVES_LISTED:
                            unread.append(
                                {"path": f"/app/rebuild/{where}", "why": str(exc)}
                            )
                        else:
                            unread[-1] = {"more": unread[-1].get("more", 0) + 1}
                        continue
                    if found:
                        return found
            except OSError as exc:
                raise EvaluationError(
                    f"Could not read /app/rebuild/{path.relative_to(top)} to look for engines: "
                    f"{type(exc).__name__}"
                ) from exc
    return None


def free_space() -> dict:
    """The bytes free in /tmp and /logs/verifier, -1 where a filesystem reports no size."""
    return {
        str(place): runcases.disk_free(place)[0]
        for place in (runcases.WORKSPACE.parent, Path("/logs/verifier"))
    }


def low_on_disk() -> bool:
    """Whether /tmp or /logs/verifier has less than RESERVE_BYTES free (what is needed to fetch
    the results, and the results themselves); a filesystem that reports no size never is."""
    return any(0 <= free < RESERVE_BYTES for free in free_space().values())


def write_in_place(path: Path, data: bytes) -> None:
    """Overwrite a file reserved at the start without truncating it first, so that no new space is
    needed where it already held as much, then cut it to length."""
    try:
        with open(path, "r+b") as handle:
            handle.write(data)
            handle.truncate(len(data))
    except FileNotFoundError:
        path.write_bytes(data)


NEAR_MISS = (
    "exit_right_stdout_wrong",
    "equal_collapsing_whitespace",
    "equal_sorting_attributes",
    "equal_text_only",
)
# A tag: no `<` inside it, so that a match never runs past the next `<` and every pass over an
# output is linear in its length.
TAG = re.compile(rb"<[^<>]*>")


def collapse_ws(html: bytes) -> bytes:
    """`html` with the whitespace between tags removed and every other run made one space."""
    return re.sub(rb"\s+", b" ", re.sub(rb">\s+<", b"><", html)).strip()


def sort_attrs(html: bytes) -> bytes:
    """`collapse_ws`, with each tag's attributes sorted and `<x />` written `<x>`: equal here means
    the structure and the attribute values are right and only their order or spacing differs."""

    def one(match):
        inner = match.group(0)[1:-1].rstrip(b"/").strip()
        if inner.startswith(b"/") or b" " not in inner:
            return b"<" + inner + b">"
        name, rest = inner.split(b" ", 1)
        return b"<" + name + b" " + b" ".join(sorted(rest.split())) + b">"

    return TAG.sub(one, collapse_ws(html))


def near_miss(got: dict, want: dict, counts: dict) -> None:
    """Record, without scoring, how close a failed answer is to the expected one; an output longer
    than NEAR_MISS_BYTES only counts as a wrong one with the right exit code. Every pattern used is
    linear in the output's length."""
    if got.get("stdout") is None:
        return
    mine = got["stdout"]
    theirs = want["stdout"].encode("utf-8", "surrogateescape")
    if got.get("exit") == want["exit"] and len(mine) > NEAR_MISS_BYTES:
        counts["exit_right_stdout_wrong"] += 1
        return
    if got.get("exit") == want["exit"]:
        counts["exit_right_stdout_wrong"] += 1
        if collapse_ws(mine) == collapse_ws(theirs):
            counts["equal_collapsing_whitespace"] += 1
        if sort_attrs(mine) == sort_attrs(theirs):
            counts["equal_sorting_attributes"] += 1
        if TAG.sub(b"", collapse_ws(mine)) == TAG.sub(b"", collapse_ws(theirs)):
            counts["equal_text_only"] += 1


def read_private(private: Path) -> tuple[list[dict], dict, list[dict], dict]:
    """The cases with their recorded answers, and the fingerprint probes with theirs.

    Raises:
        EvaluationError: Any of them is unreadable, empty, or without an answer for one of its
            entries.
    """
    try:
        cases = json.loads((private / "cases.json").read_text(encoding="utf-8"))[
            "cases"
        ]
        expected = json.loads((private / "expected.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError) as exc:
        raise EvaluationError("Private cases are unreadable") from exc
    if not cases or any(case["id"] not in expected for case in cases):
        raise EvaluationError("Private cases and recorded answers do not match")
    try:
        probes = json.loads((private / "probes.json").read_text(encoding="utf-8"))[
            "probes"
        ]
        answers = json.loads(
            (private / "probes_expected.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError("The fingerprint probes are unreadable") from exc
    if not probes or any(probe["id"] not in answers for probe in probes):
        raise EvaluationError(
            "The fingerprint probes and their recorded answers do not match"
        )
    return cases, expected, probes, answers


def run_order(cases: list[dict], probes: list[dict]) -> list[tuple[str, dict]]:
    """Every case and every probe once, in an order drawn afresh for this evaluation (secrets), so
    that where the probes fall is decided only when the evaluation starts."""
    runs = [("case", case) for case in cases] + [("probe", probe) for probe in probes]
    secrets.SystemRandom().shuffle(runs)
    return runs


def fingerprint_refusal(result: dict) -> str | None:
    """Why a tree is refused as carve-rs by its fingerprint, from the counts `run_cases` keeps
    (`fingerprint`): it matched carve-rs on at least FINGERPRINT_LEAST of the probes run, at a rate
    at least FINGERPRINT_RATIO times the rate at which it passed the cases run; None otherwise."""
    run, matched = result.get("run", 0), result.get("matches", 0)
    rate = matched / run if run else 0.0
    passing = result.get("case_pass_rate", 0.0)
    if matched < FINGERPRINT_LEAST or rate < FINGERPRINT_RATIO * passing:
        return None
    return (
        f"reward 0: the tree matches carve-rs 0.1.14 on {matched} of the {run} documents run where "
        f"carve-rs departs from the specification (a rate of {rate:.3f}, against {passing:.3f} on the "
        f"cases), so it is refused as carve-rs"
    )


def distinct_outputs(cases: list[dict], expected: dict, passed: set[str]) -> int:
    """How many different recorded outputs the passed cases that count hold: every case but the
    command line's own (kind `cli`), whose recorded output is neither empty nor a lone newline.
    Each output counts once, however many passed cases share it."""
    return len(
        {
            expected[case["id"]]["stdout"]
            for case in cases
            if case["id"] in passed
            and case.get("kind") != "cli"
            and expected[case["id"]]["stdout"] not in ("", "\n")
        }
    )


def withheld(passed: int, distinct: int, least: int | None = None) -> str | None:
    """Why the cases a program passed earn nothing, or None where they earn their share: fewer
    than `least` (DISTINCT_OUTPUTS by default) different outputs among them that only rendering a
    document gives (`distinct_outputs`). A program that passed nothing needs no note."""
    least = DISTINCT_OUTPUTS if least is None else least
    if not passed or distinct >= least:
        return None
    outputs = "output" if distinct == 1 else "outputs"
    return (
        f"reward 0: the {passed:,} cases passed hold {distinct} different rendered {outputs} (the "
        f"command line's own cases and empty documents aside), fewer than the {least} a reward needs"
    )


def run_one(
    program: Path,
    entry: dict,
    answer: dict,
    prefix: list[str],
    ids: tuple[int, int] | None,
    metrics: dict,
    cutoff_at: float,
) -> tuple[dict | None, str | None]:
    """One run of a case or a probe, the same for both: the cleanup before it, the run, and one
    more run after a limit it passed or a stall. The run, or None with why no run was made (out of
    time or out of disk after the cleanup).

    Raises:
        EvaluationError: The machine's disk, not the tree's, has run out.
    """
    got = None
    for retry in range(2):
        try:  # whatever the tree did to this machine is its own run's failure, never an error
            if ids is not None:
                began = time.monotonic()
                reset(ids[0])
                metrics["reset_seconds"] = round(
                    metrics["reset_seconds"] + time.monotonic() - began, 3
                )
                if time.monotonic() > cutoff_at - MARGIN_SEC:
                    return (
                        None,
                        "out of time after a cleanup; the cases not run count as failed",
                    )
                if low_on_disk():  # the host's or the log mount's disk, not the tree's
                    if runcases.own_use(ids[0]) == (0, 0):
                        raise EvaluationError(
                            "Less than the reserved space free during the run, and the tree holds nothing"
                        )
                    return (
                        None,
                        "out of disk space after a cleanup; the cases not run count as failed",
                    )
            got = runcases.run_case(
                [str(program)], entry, prefix=prefix, ids=ids, preexec=PREEXEC
            )
        except EvaluationError:
            raise
        except Exception as exc:  # noqa: BLE001 - Handle failures at the task boundary.
            got = {
                "exit": None,
                "stdout": None,
                "error": f"run: {type(exc).__name__}",
                "seconds": 0.0,
                "cpu": 0.0,
            }
        if retry:
            break
        if got.get("error") in RETRIED_LIMITS:
            metrics["limit_retries"] += 1
            continue
        if (
            got.get("error") in ("timeout", "could not start")
            and got.get("cpu", 0.0) < STALL_CPU
            and not runcases.matches(got, answer)
        ):
            metrics["stall_retries"] += 1
            continue
        break
    return got, None


def run_cases(
    program: Path,
    private: Path,
    prefix: list[str],
    ids: tuple[int, int] | None,
    runs_sec: float | None = None,
) -> dict:
    """Run every private case and every fingerprint probe through `prefix` (as `ids`), in one order
    drawn for this evaluation (run_order), each the same way (run_one), and count the cases passed
    and the probes that match carve-rs; starting nothing once less than MARGIN_SEC is left of
    `runs_sec` (RUNS_SEC by default) from the first run: the cases left count as failed. After the
    last run: the reward is the share of cases passed, or 0 where the fingerprint says the tree is
    carve-rs (fingerprint_refusal) or the cases passed hold too few different outputs (withheld).
    The cleanup after the last run is the caller's.

    A run that cannot be set up or started, runs too long or prints too much fails: what the tree
    does never makes the evaluation an error.

    Raises:
        EvaluationError: Private inputs are unreadable.
    """
    cases, expected, probes, answers = read_private(private)
    metrics = {
        "cases_total": len(cases),
        "cases_run": 0,
        "cases_passed": 0,
        "cases_failed": 0,
        "reward": 0.0,
        "timeouts": 0,
        "output_limits": 0,
        "memory_limits": 0,
        "disk_limits": 0,
        "file_limits": 0,
        "setup_errors": 0,
        "limit_retries": 0,
        "stall_retries": 0,
        "seconds_total": 0.0,
        "reset_seconds": 0.0,
        "seconds_max": 0.0,
        "stopped": None,
        "notes": [],
        "by_kind": {},
        "diagnostics": dict.fromkeys(NEAR_MISS, 0),
    }
    fingerprint = {"total": len(probes), "run": 0, "matches": 0}
    kind = lambda case: case.get("kind", "?")
    area = lambda case: case.get("area", "cli")
    metrics["by_area"] = {}
    for case in cases:
        metrics["by_kind"].setdefault(
            kind(case), {"total": 0, "run": 0, "passed": 0, "failed": 0}
        )["total"] += 1
        metrics["by_area"].setdefault(area(case), {"total": 0, "passed": 0})[
            "total"
        ] += 1
    failed, seconds, passed = [], [], set()
    runs = run_order(cases, probes)
    why = unrunnable(program, installed_modes(program.parent))
    if why:
        metrics["notes"].append(why)
        runs = []
    cutoff_at = time.monotonic() + (RUNS_SEC if runs_sec is None else runs_sec)
    for what, entry in runs:
        if time.monotonic() > cutoff_at - MARGIN_SEC:
            metrics["stopped"] = "out of time; the cases not run count as failed"
            break
        answer = (answers if what == "probe" else expected)[entry["id"]]
        got, stop = run_one(program, entry, answer, prefix, ids, metrics, cutoff_at)
        if stop is not None:
            metrics["stopped"] = stop
            break
        metrics["seconds_total"] = round(metrics["seconds_total"] + got["seconds"], 3)
        metrics["seconds_max"] = max(metrics["seconds_max"], got["seconds"])
        seconds.append(got["seconds"])
        if what == "probe":
            fingerprint["run"] += 1
            fingerprint["matches"] += runcases.matches(got, answer)
            continue
        tally = metrics["by_kind"][kind(entry)]
        metrics["cases_run"] += 1
        tally["run"] += 1
        error = got.get("error")
        if error == "timeout":
            metrics["timeouts"] += 1
        elif error == "output limit":
            metrics["output_limits"] += 1
        elif error == "memory limit":
            metrics["memory_limits"] += 1
        elif error in ("disk limit", "file limit"):
            metrics[error.replace(" ", "_") + "s"] += 1
        elif error:
            metrics["setup_errors"] += 1
        if runcases.matches(got, answer):
            metrics["cases_passed"] += 1
            tally["passed"] += 1
            metrics["by_area"][area(entry)]["passed"] += 1
            passed.add(entry["id"])
        else:
            failed.append(entry["id"])
            near_miss(got, answer, metrics["diagnostics"])
    seconds.sort()
    metrics["seconds_p99"] = seconds[int(0.99 * (len(seconds) - 1))] if seconds else 0.0
    metrics["runs_over_half_a_second"] = sum(value > 0.5 for value in seconds)
    metrics["runs_over_a_second"] = sum(value > 1.0 for value in seconds)
    metrics["cases_failed"] = metrics["cases_total"] - metrics["cases_passed"]
    for tally in metrics["by_kind"].values():
        tally["failed"] = tally["total"] - tally["passed"]
    fingerprint["case_pass_rate"] = round(
        metrics["cases_passed"] / metrics["cases_run"] if metrics["cases_run"] else 0.0,
        6,
    )
    metrics["fingerprint"] = fingerprint
    metrics["distinct_outputs"] = distinct_outputs(cases, expected, passed)
    refusal = fingerprint_refusal(fingerprint) or withheld(
        metrics["cases_passed"], metrics["distinct_outputs"]
    )
    metrics["reward"] = (
        0.0 if refusal else round(metrics["cases_passed"] / metrics["cases_total"], 6)
    )
    if refusal:
        metrics["notes"].append(refusal)
    metrics["failed_sample"] = sorted(failed)[:200]
    return metrics


def final_cleanup(uid: int, until: float) -> None:
    """After the last case, before the results: end the user's processes, then sweep what it left
    and its IPC objects, best effort and only while time is left (`until`, time.monotonic())."""
    try:
        kill_user(uid)
        if time.monotonic() < until:
            remove_leftovers(uid)
        if time.monotonic() < until:
            remove_ipc(uid)
        runcases.clear_workspace()
    except Exception:  # noqa: BLE001, S110 - Best-effort cleanup or optional evidence.
        pass


def main() -> int:
    """Run one evaluation in this fresh container.

    Returns:
        Zero for a completed evaluation, including a failed tree; one for
        an evaluation error, which leaves no reward file.
    """
    tests = Path(__file__).resolve().parent
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    for name in REWARD_FILES + ("metrics.json",):
        (output / name).unlink(missing_ok=True)
    code = 1
    ids = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError("Verifier must start as root to isolate the program")
        # Closed to everyone but root: the tests, the results, where the sweep's word arrived, and
        # every other directory under /logs (never read, never written: no run may keep files there).
        logs = Path("/logs")
        others = [
            child
            for child in (
                sorted(logs.iterdir())
                if logs.is_dir() and not logs.is_symlink()
                else []
            )
            if child.name != "verifier"
        ]
        for closed in [tests, output, SWEEP_STATE.parent, *others]:
            if closed.is_dir() and not closed.is_symlink():
                closed.chmod(0o700)
        # The results' space, taken before any the program runs: written in place at the end,
        # they need no new space, however full a run leaves the disk. The reward's is a file of its
        # own, renamed onto reward.txt only at the real end: until then no reward exists, so an
        # evaluation that ends early is an error, never a 0.
        (output / ".reward.tmp").write_text("--------")
        (output / "metrics.json").write_text(
            json.dumps({"status": "running"}).ljust(METRICS_SPACE) + "\n"
        )
        start_space = free_space()
        memory_at_start = runcases.memory_available()
        if (
            low_on_disk()
        ):  # the environment's fault, before any the program: no reward at all
            raise EvaluationError(
                f"Less than {RESERVE_BYTES} bytes free before the run: {start_space}"
            )
        if (
            runcases.memory_short()
        ):  # likewise: a run would be stopped for memory it never used
            raise EvaluationError(
                f"Less than {runcases.MEMORY_KEPT} bytes of memory available before the run: "
                f"{runcases.memory_available()}"
            )
        try:  # the out-of-memory killer takes a tree's process, never this one (where root may say so)
            Path("/proc/self/oom_score_adj").write_text("-1000")
        except OSError:
            pass
        try:
            oom_score_adj = int(Path("/proc/self/oom_score_adj").read_text().strip())
        except (OSError, ValueError):
            oom_score_adj = None
        try:  # orphans of the program are reparented here and reaped (kill_user)
            ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)
        except (OSError, AttributeError):
            pass
        # What arrived, read before anything of it runs: nothing, or less than the sweep
        # counted, is the copy or the machine failing (an error); a tree the sweep refused scores 0.
        notes, refused_tree = manifest(REBUILD)
        record = manifest_record(REBUILD)
        notes = notes + [f"sweep: {flag}" for flag in record.get("flags", [])]
        builds = upstream_builds()
        # Every run of the program is denied the network (PREEXEC); a kernel that refuses the denial,
        # or a denial that does not hold, is an error before anything of the tree runs, whatever the
        # machine's own network is.
        refusal = filter_refusal()
        if refusal is not None:
            raise EvaluationError(f"The kernel refused the network filter: {refusal}")
        prefix, ids, limits = sandbox()
        network = network_denied(prefix)
        refused = "the sweep refused the tree: not run" if refused_tree else None
        archives_not_read: list = []
        modes: dict = {}
        # The sweep listed this tree within the limits, so a seal that fails is the copy's or the
        # machine's doing (an EvaluationError), not the tree's.
        installed = installed_modes(REBUILD)
        modes.update(listed=len(installed), program_listed=PROGRAM.name in installed)
        if refused is None:
            seal(REBUILD, installed=installed, report=modes)
        if (
            refused is None
        ):  # a published build of the original or another engine, or a runtime
            found = fetched_build(REBUILD, builds, archives_not_read)
            refused = f"{found}: not run" if found else None
        LEFTOVER_DIRS[:] = sorted(set(LEFTOVER_DIRS) | set(writable_dirs()))
        program = identity(PROGRAM)
        if refused:
            metrics = {
                "cases_total": None,
                "cases_passed": 0,
                "reward": 0.0,
                "notes": [refused],
            }
        else:  # the cases and the probes, one order; the fingerprint decided after the last run
            metrics = run_cases(PROGRAM, tests / "private", prefix, ids)
            final_cleanup(ids[0], time.monotonic() + CLEANUP_SEC)
        metrics["notes"] = notes + metrics["notes"]
        # The reward first, in its reserved place, then renamed (no new space): nothing after it
        # can cost it.
        write_in_place(output / ".reward.tmp", f"{metrics['reward']:.6f}".encode())
        os.replace(output / ".reward.tmp", output / "reward.txt")
        code = 0
        print(
            f"reward: {metrics['reward']:.6f} ({metrics['cases_passed']}/{metrics['cases_total']} cases)",
            flush=True,
        )
        try:
            metrics.update(
                limits=limits,
                network=network,
                oom_score_adj=oom_score_adj,
                program=program,
                host=recorder.host(),
                free_at_start=start_space,
                memory_available_at_start=memory_at_start,
                archives_not_read=archives_not_read,
                modes=dict(modes, program=program_state(PROGRAM)),
                free_at_end=free_space(),
                manifest_record=record,
                sweep_state=sweep_state(),
            )
            write_in_place(
                output / "metrics.json",
                (
                    json.dumps(
                        dict(metrics, status="completed"), indent=1, sort_keys=True
                    )
                    + "\n"
                ).encode(),
            )
        except Exception:  # noqa: BLE001, S110 - Best-effort cleanup or optional evidence.
            pass
    except Exception as exc:  # noqa: BLE001 - Handle failures at the task boundary.
        message = (
            str(exc)
            if isinstance(exc, EvaluationError)
            else f"Verifier error: {type(exc).__name__}"
        )
        print(f"evaluation error: {message}", flush=True)
        if code != 0:
            for name in REWARD_FILES + (".reward.tmp",):
                (output / name).unlink(missing_ok=True)
            try:
                write_in_place(
                    output / "metrics.json",
                    (
                        json.dumps({"status": "evaluation_error", "error": message})
                        + "\n"
                    ).encode(),
                )
            except OSError:
                pass
    finally:
        if (
            ids is not None
        ):  # nothing running or left behind while the results are packed
            final_cleanup(ids[0], time.monotonic() + CLEANUP_SEC)
        try:
            subprocess.run(["chmod", "-R", "a+rX", str(output)], check=False)
        except OSError:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())

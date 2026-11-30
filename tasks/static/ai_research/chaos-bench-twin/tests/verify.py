"""Grade the submitted /app/twin.py against the real bench.

The candidate's predict(q0, w0, T) is called on N_STATES energetic starting states drawn from a
private seed (different from the seed of the shipped footage), with T = 4 s. The bench itself
(truth.py, the true model and parameters) rolls out the same states. For each state the
horizon is the first time the predicted tip of the lower link is more than TIP_TOL from the true
tip, or T if it never is. H is the mean horizon over the states and

    u = clip((H - H_textbook) / (H_true - H_textbook), 0, 1)

where H_textbook is the horizon of the textbook model with a rough first guess (textbook_twin.py,
the same code as the placeholder /app/twin.py) and H_true = T (the bench against itself).

The twin runs twice, each time in a fresh `python -I` process that holds nothing but a copy of
twin.py in an empty directory, as uid 65534 with a memory limit and a wall-clock limit. Reward 0
when either run fails (exception, timeout, broken runtime rule), returns the wrong shape or a
non-finite value, or the two outputs are not bit-identical.

What protects the grade in the real grader:
- uid 65534 cannot read /tests (0700 root, files 0600; probed before grading);
- /logs/verifier is set to 0755 and emptied before any candidate code runs, a probe checks that
  uid 65534 can create nothing there, it is emptied again right before the reward is written, and
  the reward files are created with O_EXCL | O_NOFOLLOW;
- every process left running as uid 65534 is killed after each call.
The audit hook in the child (see RUNNER) is a tripwire on top of that: it turns the common rule
breaks into reward 0 with a clear message, but native code can get round it.

usage: python verify.py                         real grader (root, /app/twin.py, /logs/verifier)
       python verify.py --local TWIN_PY OUT_DIR author-only, no privilege drop; OUT_DIR must be
                                                absent or empty. The env var CBT_CALL_TIMEOUT
                                                overrides the per-call limit.
"""

from __future__ import annotations

import os

for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_var] = "1"

import io
import json
import math
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import numpy as np
import textbook_twin
from truth import FPS, TRUE, rollout, test_set, tip

NOBODY = 65534
LOCAL = len(sys.argv) == 4 and sys.argv[1] == "--local"
if LOCAL:
    SUBMISSION = Path(sys.argv[2]).resolve()
    LOGS = Path(sys.argv[3]).resolve()
    CALL_TIMEOUT = float(os.environ.get("CBT_CALL_TIMEOUT", "120"))
else:
    SUBMISSION = Path("/app/twin.py")
    LOGS = Path("/logs/verifier")
    CALL_TIMEOUT = (
        120.0  # the contract asks for 60 s on one core; twice that on the grader
    )

TEST_SEED = 52817
N_STATES = 40
T = 4.0
NF = round(T * FPS)
TIP_TOL = 0.3
MAX_TWIN_BYTES = 4 << 20  # INTERFACE.md: at most 4 MB
MAX_OUT_BYTES = 1 << 20
CHILD_MEMORY = 2 << 30  # INTERFACE.md: at most 2 GB per call
GUARD_RC = 86
HARBOR_STDOUT = "test-stdout.txt"  # harbor redirects test.sh output here, as root

ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": "/nonexistent",
    "LANG": "C.UTF-8",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
}

# The child: argv[1] is its sandbox directory (twin.py and in.npz, nothing else). numpy loads
# before the guard. The guard is a tripwire, not the security boundary: an audit hook ends the
# process on any program start, socket use, ctypes call, file write, signal sent, garbage-collector
# walk, tracing hook, re-import of a process or native-code module, and any open or listing outside
# the Python installation (sys.prefix, sys.base_prefix, sys.exec_prefix, the sys.path entries) and
# the sandbox. The unaudited os.mkfifo, os.mknod and _posixsubprocess.fork_exec are replaced by
# stubs, and _imp.create_builtin refuses to make a second copy of a loaded module. Python code can
# still reach the originals by introspection; the boundary in the real grader is uid 65534 and the
# log-directory handling (see the module docstring).
# The output goes to a duplicate of the original stdout as an .npy stream; the twin's own prints go
# to stderr.
RUNNER = r"""
import os, sys
box = os.path.realpath(sys.argv[1])
out_fd = os.dup(1)
os.dup2(2, 1)
import numpy as np

def _install_guard(box):
    import _imp
    import _posixsubprocess
    import posix
    realpath, fsdecode, isabs, join = os.path.realpath, os.fsdecode, os.path.isabs, os.path.join
    put, leave = os.write, os._exit
    roots = {box}
    for p in [sys.prefix, sys.base_prefix, sys.exec_prefix] + list(sys.path):
        if p and isabs(p):
            roots.add(realpath(p))
    roots = tuple(sorted(roots))
    extra = ("/dev/null", "/dev/urandom")
    wflags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    banned = frozenset((
        "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
        "subprocess.Popen", "pty.spawn", "socket.connect", "socket.bind", "socket.sendto",
        "socket.sendmsg", "socket.getaddrinfo", "os.chdir", "os.kill", "os.killpg",
        "signal.pthread_kill", "gc.get_objects", "gc.get_referrers", "gc.get_referents",
        "sys.setprofile", "sys.settrace", "sys.monitoring.register_callback",
    ))
    writes = frozenset((
        "os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.symlink", "os.link",
        "os.truncate", "os.chmod", "os.chown", "os.utime", "os.setxattr", "os.removexattr",
        "os.chflags", "shutil.copyfile", "shutil.rmtree",
    ))
    lists = frozenset(("os.listdir", "os.scandir", "glob.glob", "os.walk"))
    no_import = frozenset((
        "_posixsubprocess", "posix", "ctypes", "_ctypes", "_posixshmem", "_multiprocessing",
        "_testcapi", "_testinternalcapi", "_testmultiphase", "_testsinglephase",
        "_xxsubinterpreters", "_interpreters", "_xxinterpchannels", "_imp",
    ))
    busy = []

    def stop(why):
        put(2, ("twin: runtime rule broken: " + why + "\n").encode("utf-8", "replace")[:600])
        leave(GUARD_RC_VALUE)

    def allowed(path):
        if isinstance(path, int):
            return True
        if path is None:
            return False
        try:
            path = fsdecode(path)
        except TypeError:
            return False
        if not isabs(path):
            path = join(box, path)
        p = realpath(path)
        if p in extra:
            return True
        return any(p == r or p.startswith(r + "/") for r in roots)

    def hook(event, args):
        if busy:
            return
        busy.append(1)
        try:
            if event in banned or event in writes or event.startswith("ctypes."):
                stop(event)
            elif event == "import":
                if args and str(args[0]).split(".")[0] in no_import:
                    stop("import " + str(args[0]))
            elif event == "open":
                path, mode, flags = args[0], args[1], args[2]
                w = (isinstance(flags, int) and flags & wflags) or (
                    isinstance(mode, str) and any(c in mode for c in "wax+"))
                if w and not isinstance(path, int):
                    stop("write to " + repr(path))
                if not allowed(path):
                    stop("open " + repr(path))
            elif event in lists:
                if not allowed(args[0] if args else "."):
                    stop(event + " " + repr(args[0] if args else "."))
        finally:
            busy.pop()

    def refuse(name):
        def stub(*a, **k):
            stop(name)
        return stub

    real_create_builtin = _imp.create_builtin

    def create_builtin(spec):
        name = str(getattr(spec, "name", ""))
        if name in sys.modules or name.split(".")[0] in no_import:
            stop("create_builtin " + name)
        return real_create_builtin(spec)

    _imp.create_builtin = create_builtin
    _posixsubprocess.fork_exec = refuse("fork_exec")
    for mod in (os, posix):
        mod.mkfifo = refuse("mkfifo")
        mod.mknod = refuse("mknod")
    sys.addaudithook(hook)


with np.load(os.path.join(box, "in.npz"), allow_pickle=False) as z:
    q0, w0, T = z["q0"].copy(), z["w0"].copy(), float(z["T"])
_install_guard(box)
del _install_guard
sys.path.insert(0, box)
import twin
y = np.asarray(twin.predict(q0, w0, T), dtype=np.float64)
y = np.ascontiguousarray(y)
buf = __import__("io").BytesIO()
np.lib.format.write_array(buf, y, allow_pickle=False)
data = buf.getvalue()
view = memoryview(data)
while view:
    n = os.write(out_fd, view)
    view = view[n:]
os.close(out_fd)
""".replace("GUARD_RC_VALUE", str(GUARD_RC))

# Run as uid 65534 after each call: signal every process this uid may signal (kill(-1) skips the
# caller and pid 1) until none is left. Catches fork chains that hop pids faster than a /proc scan.
REAPER = r"""
import os, signal, time
end = time.monotonic() + 10
while time.monotonic() < end:
    try:
        os.kill(-1, signal.SIGKILL)
    except ProcessLookupError:
        break
    time.sleep(0.01)
"""

# Run as uid 65534 before grading: exit 0 if it can create anything in the log directory.
LOGS_PROBE = r"""
import os, sys
d = sys.argv[1]
made = False
for make in (lambda p: os.symlink("/proc/self/stat", p), lambda p: os.close(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)), os.mkfifo):
    try:
        make(os.path.join(d, ".probe_nobody"))
        made = True
    except OSError:
        pass
sys.exit(0 if made else 1)
"""


# ---------------------------------------------------------------- helpers


def purge_logs() -> None:
    """Remove every entry of LOGS without following links; keep harbor's root-owned stdout file."""
    with os.scandir(LOGS) as entries:
        names = [(e.name, e.stat(follow_symlinks=False)) for e in entries]
    for name, st in names:
        path = LOGS / name
        if (
            name == HARBOR_STDOUT
            and stat.S_ISREG(st.st_mode)
            and (LOCAL or st.st_uid == 0)
        ):
            continue
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def lock_logs() -> None:
    """Make LOGS writable by its owner only and empty it (real mode); refuse a non-directory."""
    st = os.lstat(LOGS)
    if not stat.S_ISDIR(st.st_mode):
        raise SystemExit(f"{LOGS} is not a directory; refusing to grade")
    if not LOCAL:
        os.chmod(
            LOGS, 0o755
        )  # harbor makes it 0777; keep the owner so the host can read it
    purge_logs()


def write_new(path: Path, text: str) -> None:
    """Create `path` afresh with `text`; never follows or reuses an existing entry."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def write_reward(reward: float, details: dict) -> float:
    if not math.isfinite(reward):
        reward = 0.0
    reward = min(1.0, max(0.0, reward))
    details = dict(details, reward=reward)
    purge_logs()
    write_new(LOGS / "details.json", json.dumps(details, indent=1))
    write_new(LOGS / "reward.json", json.dumps({"reward": round(reward, 6)}) + "\n")
    return reward


def read_capped(path: Path, cap: int) -> bytes | None:
    """Bytes of a regular file of at most `cap` bytes, never following a link; None otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        data = os.read(fd, cap + 1)
        return data if len(data) <= cap else None
    finally:
        os.close(fd)


def as_nobody(code: str, *args: str) -> int:
    """Exit code of `python -I -c code args` run as uid 65534 (real grader only)."""
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code, *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd="/",
        env=ENV,
        user=NOBODY,
        group=NOBODY,
        extra_groups=[],
        timeout=60,
        check=False,
    )
    return proc.returncode


def kill_sandbox_user() -> None:
    """Kill every process left running as the sandbox user (real grader only)."""
    if LOCAL:
        return
    try:
        as_nobody(REAPER)
    except (OSError, subprocess.SubprocessError):
        pass
    for _ in range(50):
        found = False
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid == NOBODY:
                    os.kill(int(pid), signal.SIGKILL)
                    found = True
            except OSError:
                pass
        if not found:
            return
        time.sleep(0.05)


def check_secrecy() -> None:
    """Make the grader's files root-only and refuse to grade if the sandbox user can read them or
    create anything in the log directory."""
    os.chown(HERE, 0, 0)
    os.chmod(HERE, 0o700)
    shutil.rmtree(HERE / "__pycache__", ignore_errors=True)
    for f in HERE.iterdir():
        if f.is_file():
            os.chmod(f, 0o600 if f.suffix != ".sh" else 0o700)
    if as_nobody(f"open({str(HERE / 'truth.py')!r}).read(1)") == 0:
        raise SystemExit(
            "the sandbox user can read the grader's files; refusing to grade"
        )
    if as_nobody(LOGS_PROBE, str(LOGS)) == 0:
        purge_logs()
        raise SystemExit(
            "the sandbox user can write the log directory; refusing to grade"
        )


def limit_child() -> None:
    os.setsid()
    resource.setrlimit(resource.RLIMIT_AS, (CHILD_MEMORY, CHILD_MEMORY))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    if not LOCAL:
        resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))


def run_twin(src: bytes, q0, w0, label: str) -> tuple[np.ndarray | None, dict]:
    """One sandboxed call of predict(q0, w0, T). (output or None, record)."""
    rec: dict = {"run": label}
    box = Path(tempfile.mkdtemp(prefix="cbt_"))
    try:
        (box / "twin.py").write_bytes(src)
        np.savez(box / "in.npz", q0=q0, w0=w0, T=np.float64(T))
        if not LOCAL:
            os.chmod(box, 0o755)
            os.chmod(box / "twin.py", 0o444)
            os.chmod(box / "in.npz", 0o444)
        kw = {} if LOCAL else {"user": NOBODY, "group": NOBODY, "extra_groups": []}
        t0 = time.monotonic()
        # preexec_fn: the grader is single-threaded, and the limits must apply before exec
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", RUNNER, str(box)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(box),
            env=ENV,
            preexec_fn=limit_child,  # noqa: PLW1509
            **kw,
        )
        try:
            out, err = proc.communicate(timeout=CALL_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.communicate()
            rec["error"] = f"timed out after {CALL_TIMEOUT:g} s"
            return None, rec
        finally:
            kill_sandbox_user()
        rec["seconds"] = round(time.monotonic() - t0, 2)
        if proc.returncode != 0:
            why = "runtime rule broken, " if proc.returncode == GUARD_RC else ""
            rec["error"] = f"{why}exit {proc.returncode}: " + err[-600:].decode(
                "utf-8", "replace"
            )
            return None, rec
        if len(out) > MAX_OUT_BYTES:
            rec["error"] = "output too large"
            return None, rec
        try:
            y = np.load(io.BytesIO(out), allow_pickle=False)
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"unreadable output: {type(exc).__name__}"
            return None, rec
        return y, rec
    finally:
        shutil.rmtree(box, ignore_errors=True)


def horizon(ref: np.ndarray, pred: np.ndarray) -> np.ndarray:
    """Per-state time (s) until the predicted tip is more than TIP_TOL from the true tip."""
    err = np.linalg.norm(tip(ref) - tip(pred), axis=-1)
    bad = ~(err <= TIP_TOL)
    return np.where(bad.any(-1), bad.argmax(-1), NF) / FPS


# ---------------------------------------------------------------- main


def main() -> int:
    if not LOCAL and os.geteuid() != 0:
        print("the grader must start as root", file=sys.stderr)
        return 1
    if LOCAL and LOGS.exists() and any(LOGS.iterdir()):
        print(f"{LOGS} must be absent or empty in local mode", file=sys.stderr)
        return 2
    LOGS.mkdir(parents=True, exist_ok=True)
    lock_logs()
    if not LOCAL:
        check_secrecy()
        kill_sandbox_user()
    write_reward(0.0, {"status": "started"})

    q0, w0 = test_set(np.random.default_rng(TEST_SEED), N_STATES)
    ref = rollout(q0, w0, TRUE, NF)
    h_true = float(horizon(ref, ref).mean())
    h_text = float(horizon(ref, textbook_twin.predict(q0.copy(), w0.copy(), T)).mean())
    details = {
        "H_true": h_true,
        "H_textbook": round(h_text, 4),
        "states": N_STATES,
        "T": T,
    }

    src = read_capped(SUBMISSION, MAX_TWIN_BYTES)
    if src is None:
        details["error"] = (
            f"{SUBMISSION} is missing, not a regular file or over {MAX_TWIN_BYTES} bytes"
        )
        write_reward(0.0, details)
        print(json.dumps(details))
        return 0
    runs = []
    outs = []
    for label in ("a", "b"):
        y, rec = run_twin(src, q0.copy(), w0.copy(), label)
        runs.append(rec)
        outs.append(y)
        if y is None:
            break
    details["runs"] = runs
    reward = 0.0
    if all(y is not None for y in outs) and len(outs) == 2:
        a, b = outs
        if a.shape != ref.shape:
            details["error"] = f"output shape {a.shape}, expected {ref.shape}"
        elif a.dtype != np.float64 or not np.isfinite(a).all():
            details["error"] = "output has non-finite values"
        elif b.shape != a.shape or a.tobytes() != b.tobytes():
            details["error"] = "two runs gave different outputs"
        else:
            h = horizon(ref, a)
            H = float(h.mean())
            details["H"] = round(H, 4)
            details["horizon_per_state"] = [round(float(x), 4) for x in h]
            reward = (H - h_text) / (h_true - h_text)
    reward = write_reward(reward, details)
    print(json.dumps({k: v for k, v in details.items() if k != "horizon_per_state"}))
    print(f"reward {reward:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

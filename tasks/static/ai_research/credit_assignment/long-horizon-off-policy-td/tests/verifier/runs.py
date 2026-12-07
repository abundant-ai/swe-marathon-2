"""Train the submitted learner on one case in the sandbox and record its curve."""

from __future__ import annotations

import atexit
import errno
import fnmatch
import hashlib
import json
import math
import os
import pwd
import queue
import secrets
import shutil
import stat
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar
from xml.etree import ElementTree

import numpy as np
from credit_lab import envs, exact
from credit_lab.mdp import Instance
from credit_lab.runner import BATCH_EPISODES, divergent, env_spec, value_scale
from credit_lab.sampling import sample_trajectories
from credit_lab.types import sparse_dot

from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext
from verifier.ladder import Case, build
from verifier.sandbox import THREAD_ENV, TICKS, RemoteLearner

CHECKPOINTS = 20
INIT_SECONDS = 60.0
PROBE_ROWS = 2048
# The benchmark limits CPU time only; the wall-clock guard just stops a hung call, so it is generous.
BENCHMARK_WALL_FACTOR = 2.0
SNAPSHOT_SECONDS = 20.0  # pickling the learner; times the slack factor 3, the published 60 s
LINEAR_RTOL = 1e-6
CACHE_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache"})
RESOURCE_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EMFILE, errno.ENFILE, errno.ENOMEM})


def copy_ignore(root: Path) -> Callable[[str, list[str]], set[str]]:
    """``copytree`` filter: cache and ``.git`` directories anywhere, ``.lake`` only as ``root/formal/.lake``."""
    formal = root / "formal"

    def ignore(directory: str, names: list[str]) -> set[str]:
        out = {n for n in names if n in CACHE_DIRS}
        if Path(directory) == formal and ".lake" in names:
            out.add(".lake")
        return out
    return ignore


def check_resources(exc: BaseException, what: str) -> None:
    """Raise ``EvaluationError`` if a copy failed for lack of verifier resources rather than bad content."""
    errors = [exc] if isinstance(exc, OSError) else []
    texts = [str(item) for item in (exc.args[0] if isinstance(exc, shutil.Error) and exc.args
                                    and isinstance(exc.args[0], list) else [])]
    if any(e.errno in RESOURCE_ERRNOS for e in errors) or any(
            os.strerror(code) in text for code in RESOURCE_ERRNOS for text in texts):
        raise EvaluationError(f"{what} failed for lack of verifier resources: {exc}") from exc
# Introspection and process-level patterns first: the learner shares its process with the code that
# hosts it, so reaching into that code (frames, other modules, the garbage collector) is the riskiest use.
AUDIT_PRIORITY = ("sys.modules", "__main__", "_getframe", "inspect", "gc.", "ctypes", "__import__",
                  "importlib", "builtins", "setattr(", "multiprocessing", "os.fork", "setsid", "sched_setaffinity",
                  "mmap", "shm", "sysv", "__globals__", "_current_frames", "tb_frame", "f_back", "f_globals",
                  "prctl", "copyreg", "__getstate__", "__reduce", "credit_lab.envs", "credit_lab.exact",
                  "from credit_lab import", "key_door", "umbrella", "discount_chain", "sparse_random")
AUDIT_PATTERNS = AUDIT_PRIORITY + ("open(", "os.environ", "getenv", "np.load", "pickle", "read_text", "read_bytes",
                                   "/app", "subprocess", "socket")
EXCESS_FLOOR = 1e-6
REPORT_BYTES = 64 * 2**20


@dataclass(frozen=True)
class CaseRun:
    """One run's outcome.

    Attributes:
        case: Case id.
        seed: Run seed.
        steps: Environment steps at each checkpoint.
        metric: Excess error (evaluation) or exact greedy return (control) at
            each checkpoint; ``inf``/``nan`` after divergence or failure.
        diverged: Values became non-finite or exceeded the divergence limit.
        failure: Reason the learner broke the contract, or ``None``.
        slowest_ms_per_kstep: Slowest ``update`` call, in ms per thousand transitions.
        max_value_ratio: Largest ``max |Q| / scale`` seen at checkpoints.
        final_q: Values on the feature map at the end, for determinism checks.
        checkpoint_q: Values on the feature map at every checkpoint, when kept.
        initial_q: Values on the feature map before the first update, when checkpoints are kept.
        linear_gap: Largest relative mismatch between ``q_values`` and
            ``Φθ`` for θ recovered from unit probes, on the feature map and on
            random feature combinations, when probed.
        purity_gap: Change in values caused by extra ``q_values`` calls, when tested.
        returns: ``(optimal, uniform)`` returns in control.
        peak_rss: Peak resident memory of the learner process, in bytes.
        inputs: The ``(batch, behavior, target)`` passed to every ``update``,
            when recorded, so that a repeat can replay exactly the same inputs.
    """

    case: str
    seed: int
    steps: np.ndarray
    metric: np.ndarray
    diverged: bool
    failure: str | None
    slowest_ms_per_kstep: float
    max_value_ratio: float
    final_q: np.ndarray | None = None
    checkpoint_q: tuple[np.ndarray, ...] = ()
    initial_q: np.ndarray | None = None
    linear_gap: float | None = None
    purity_gap: float | None = None
    returns: tuple[float, float] | None = None
    peak_rss: int = 0
    inputs: tuple[tuple[Any, Any, Any], ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Finished without divergence or contract failure."""
        return self.failure is None and not self.diverged

    def area(self) -> float:
        """Mean metric over checkpoints."""
        return float(np.mean(self.metric))

    def final(self) -> float:
        """Metric at the last checkpoint."""
        return float(self.metric[-1]) if len(self.metric) else math.nan

    def record(self) -> dict[str, Any]:
        """JSON-safe summary."""
        def num(x: float | None) -> float | str | None:
            return None if x is None else (float(x) if np.isfinite(x) else str(x))
        return {"case": self.case, "seed": self.seed, "ok": self.ok, "diverged": self.diverged,
                "failure": self.failure, "area": num(self.area()), "final": num(self.final()),
                "slowest_ms_per_kstep": num(self.slowest_ms_per_kstep),
                "max_value_ratio": num(self.max_value_ratio), "linear_gap": num(self.linear_gap),
                "purity_gap": num(self.purity_gap), "peak_rss_bytes": self.peak_rss,
                "curve": [num(m) for m in self.metric]}


def recover_weights(remote: RemoteLearner, instance: Instance, seconds: float) -> tuple[np.ndarray, float]:
    """Recover θ on the features in use from unit probes, and the column disagreement.

    Each probe places e_i in every action's first slot. A linear learner
    returns θ_i in every column.
    """
    feats = instance.features
    A, k = instance.mdp.num_actions, feats.max_active
    used = np.unique(feats.index[feats.value != 0])
    theta = np.zeros(feats.dim)
    spread = 0.0
    for start in range(0, len(used), PROBE_ROWS):
        rows = used[start:start + PROBE_ROWS]
        index = np.zeros((len(rows), A, k), dtype=np.int32)
        value = np.zeros((len(rows), A, k))
        index[:, :, 0] = rows[:, None]
        value[:, :, 0] = 1.0
        q = remote.q_values(index, value, seconds)
        theta[rows] = q[:, 0]
        spread = max(spread, float(np.max(np.abs(q - q[:, :1]), initial=0.0)))
    return theta, spread


def linearity_gap(remote: RemoteLearner, instance: Instance, q: np.ndarray, seed: int, seconds: float) -> float:
    """Relative mismatch between reported values and Φθ̂, including column disagreement.

    Compares the feature map's values and a batch of random combinations of
    the features in use (random active slots, signs, and scales) with the
    linear prediction from the recovered weights. Non-finite gaps count as
    infinite.
    """
    theta, spread = recover_weights(remote, instance, seconds)
    feats = instance.features
    predicted = sparse_dot(feats.index, feats.value, theta)
    rng = np.random.default_rng(seed)
    used = np.unique(feats.index[feats.value != 0])
    rows, (A, k) = 64, (instance.mdp.num_actions, feats.max_active)
    index = rng.choice(used, size=(rows, A, k)).astype(np.int32) if used.size else np.zeros((rows, A, k), np.int32)
    value = rng.normal(size=(rows, A, k)) * (rng.random((rows, A, k)) < 0.5)
    # Three leading axes, so a learner must handle any leading shape, not only (rows, A, k).
    mixed = remote.q_values(index.reshape(2, 4, 8, A, k), value.reshape(2, 4, 8, A, k), seconds).reshape(rows, A)
    scale = 1.0 + float(np.max(np.abs(q), initial=0.0)) + float(np.max(np.abs(mixed), initial=0.0))
    gap = max(float(np.max(np.abs(predicted - q), initial=0.0)),
              float(np.max(np.abs(sparse_dot(index, value, theta) - mixed), initial=0.0)), spread) / scale
    return gap if np.isfinite(gap) else float("inf")


def purity_gap(remote: RemoteLearner, instance: Instance, seed: int, seconds: float,
               snapshot_seconds: float) -> tuple[float, str | None]:
    """Check that unrelated ``q_values`` calls leave the learner unchanged.

    Takes a digest of the pickled learner, makes ``q_values`` calls on scaled
    rows of the feature map with two leading dimensions and with none, and
    takes the digest again. Returns the largest change in values on the
    feature map (``inf`` if not finite), and a problem found by comparing
    the digests or the probe replies with the scaled values they should
    equal, or ``None``.
    """
    feats = instance.features
    first = remote.snapshot(snapshot_seconds)
    before = remote.q_all(feats.index.shape[:2], seconds)
    rng = np.random.default_rng(seed)
    mismatch = 0.0
    for _ in range(3):
        rows = rng.integers(0, feats.index.shape[0], size=(5, 7))
        scale = rng.normal(size=(5, 7))
        reply = remote.q_values(feats.index[rows], feats.value[rows] * scale[..., None, None], seconds)
        mismatch = max(mismatch, float(np.max(np.abs(reply - before[rows] * scale[..., None]), initial=0.0)))
    row = int(rng.integers(0, feats.index.shape[0]))
    single = remote.q_values(feats.index[row], feats.value[row], seconds)
    mismatch = max(mismatch, float(np.max(np.abs(single - before[row]), initial=0.0)))
    after = remote.q_all(feats.index.shape[:2], seconds)
    second = remote.snapshot(snapshot_seconds)
    gap = float(np.max(np.abs(after - before), initial=0.0))
    mismatch /= 1.0 + float(np.max(np.abs(before), initial=0.0))
    problem = None
    if not mismatch <= LINEAR_RTOL:
        problem = f"q_values on scaled rows of the feature map disagreed with the scaled values by {mismatch:.2e}"
    elif first is None or second is None:
        problem = "the learner could not be pickled, so its state could not be compared around q_values calls"
    elif first != second:
        problem = "q_values changed the learner's state"
    return (gap if np.isfinite(gap) else float("inf")), problem


_CPU_LOCK = threading.Lock()
_CPUS: queue.Queue[int] | None = None


@contextmanager
def _core() -> Iterator[int]:
    """Hold one core of this machine for a learner process, so parallel runs never share one."""
    global _CPUS
    with _CPU_LOCK:
        if _CPUS is None:
            _CPUS = queue.Queue()
            for cpu in sorted(os.sched_getaffinity(0)):
                _CPUS.put(cpu)
    cpu = _CPUS.get()
    try:
        yield cpu
    finally:
        _CPUS.put(cpu)


_USER_LOCK = threading.Lock()
_USERS: queue.Queue[str] | None = None


@contextmanager
def _sandbox_user(context: VerificationContext) -> Iterator[str | None]:
    """Hold one sandbox user for a learner process, so parallel runs never share a user id.

    Runs as the current user (``None``) when the context has no sandbox user.
    """
    global _USERS
    users = context.sandbox_users or ((context.sandbox_user,) if context.sandbox_user else ())
    if not users:
        yield None
        return
    with _USER_LOCK:
        if _USERS is None:
            _USERS = queue.Queue()
            for user in users:
                _USERS.put(user)
    user = _USERS.get()
    try:
        yield user
    finally:
        kill_user(user)  # every process of the run, including ones that left its process group
        _USERS.put(user)


def kill_user(user: str | None) -> None:
    """Kill every process owned by ``user``; nothing for ``None`` (local runs as the current user)."""
    if user is None:
        return
    uid = pwd.getpwnam(user).pw_uid
    for _ in range(10):
        found = False
        for pid in processes_of(uid):
            try:
                os.kill(pid, signal.SIGKILL)
                found = True
            except OSError:
                continue
        if not found:
            break
        time.sleep(0.05)
    remove_ipc(uid)


def processes_of(uid: int) -> list[int]:
    """Pids whose real or effective uid is ``uid``, read from ``/proc/<pid>/status``.

    The ``Uid:`` line, not the owner of ``/proc/<pid>``: a process that made itself non-dumpable
    has a root-owned ``/proc`` entry but keeps its uid.
    """
    found = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/status", encoding="ascii", errors="replace") as handle:
                for line in handle:
                    if line.startswith("Uid:"):
                        ids = [int(x) for x in line.split()[1:3]]
                        if uid in ids:
                            found.append(int(entry.name))
                        break
        except (OSError, ValueError):
            continue
    return found


def remove_ipc(uid: int) -> None:
    """Remove System V shared memory, semaphores, and message queues created by ``uid``.

    They outlive their processes, so without this a later run as the same user could read them.
    """
    flags = {"shm": "-m", "sem": "-s", "msg": "-q"}
    for kind, flag in flags.items():
        try:
            lines = Path("/proc/sysvipc", kind).read_text().splitlines()
        except OSError:
            continue
        if not lines:
            continue
        header = lines[0].split()
        for line in lines[1:]:
            fields = line.split()
            try:
                row = dict(zip(header, fields, strict=True))
                owner, ident = int(row["cuid"]), row[header[1]]
            except (ValueError, KeyError):
                continue
            if owner == uid or int(row.get("uid", -1)) == uid:
                subprocess.run(["ipcrm", flag, ident], check=False, capture_output=True)


def _scratch(context: VerificationContext, user: str | None = None) -> Path:
    """Create an unguessable private working directory for one worker, owned by ``user`` if given."""
    path = context.scratch / secrets.token_hex(16)
    path.mkdir(mode=0o700)
    if user is not None:
        shutil.chown(path, user=user)
    return path


_CODE_LOCK = threading.Lock()
_CODE: dict[Path, Path] = {}


def learner_code(context: VerificationContext) -> Path:
    """A read-only, verifier-owned copy of ``td_learner`` that learner processes import from.

    Made once per process at an unguessable path under the scratch
    directory, so the learner can read its own code but not the rest of the
    workspace, whose permissions ``test.sh`` restricts to root, and cannot
    change the code between runs. A symbolic link whose target is a regular
    file inside the package becomes a copy of that file; every other link is
    dropped. A missing package leaves the copy empty, so importing it fails
    as a candidate error. Removed when the verifier exits.
    """
    with _CODE_LOCK:
        if context.app not in _CODE:
            holder = context.scratch / secrets.token_hex(16)
            holder.mkdir(mode=0o711)
            root = holder / "code"
            root.mkdir()
            source = context.app / "td_learner"
            package = root / "td_learner"
            if source.is_dir() and not source.is_symlink():
                try:
                    shutil.copytree(source, package, symlinks=True, ignore=copy_ignore(source))
                except (OSError, shutil.Error) as exc:
                    shutil.rmtree(package, ignore_errors=True)
                    check_resources(exc, "copying the learner package")
            links = sorted(p for p in root.rglob("*") if p.is_symlink())
            targets = {link: inside_file(link, package) for link in links}
            for link in links:
                link.unlink()  # never expose a file outside the package; the learner cannot read /app either
            for link, data in targets.items():
                if data is not None:
                    link.write_bytes(data)
            for path in sorted(root.rglob("*"), reverse=True):
                executable = path.is_dir() or path.stat().st_mode & 0o111
                path.chmod(0o755 if executable else 0o644)  # read-only to the learner; execute bits kept
            root.chmod(0o755)
            atexit.register(shutil.rmtree, holder, True)
            _CODE[context.app] = root
        return _CODE[context.app]


def inside_file(link: Path, package: Path) -> bytes | None:
    """The bytes of the regular file ``link`` resolves to, if that file lies inside ``package``."""
    try:
        target = link.resolve(strict=True)
        if not target.is_relative_to(package.resolve(strict=True)) or not stat.S_ISREG(target.lstat().st_mode):
            return None
        return target.read_bytes()
    except (OSError, RuntimeError):
        return None


def regular_files(root: Path, patterns: Sequence[str], *, recursive: bool = True) -> dict[str, Path]:
    """Regular files under ``root`` matching ``patterns``, found without following symbolic links.

    Keys are paths relative to ``root``. A symbolic link anywhere on the way,
    including ``root`` itself, is not followed, and a link in place of a file
    is listed with the value ``None`` so callers can treat it as changed.
    """
    found: dict[str, Path] = {}
    if root.is_symlink() or not root.is_dir():
        return found
    for directory, dirs, files in os.walk(root, followlinks=False):
        here = Path(directory)
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not (here / d).is_symlink()) if recursive else []
        for name in sorted(files) + sorted(d for d in os.listdir(here) if (here / d).is_symlink()
                                           and (here / d).is_dir()):
            path = here / name
            relative = path.relative_to(root)
            if not any(fnmatch.fnmatch(name, pattern) for pattern in patterns):
                continue
            mode = path.lstat().st_mode
            found[str(relative)] = path if stat.S_ISREG(mode) else None
    return found


def source_audit(app: Path) -> list[dict[str, Any]]:
    """Places in ``td_learner`` that read files or the environment, for the record and the theory judge.

    The learner runs in a sandbox that cannot read the workspace. Only
    regular files are read, without following symbolic links.
    """
    found = []
    for relative, path in sorted(regular_files(app / "td_learner", ("*.py",)).items()):
        if path is None:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            hits = [word for word in AUDIT_PATTERNS if word in line]
            if hits:
                found.append({"file": f"td_learner/{relative}", "line": number, "matches": hits,
                              "text": line.strip()[:200]})

    def is_test(relative: str) -> bool:
        parts = Path(relative).parts
        name = parts[-1]
        return (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
                or any(p in ("tests", "test") for p in parts[:-1]))
    # Learner code before tests, and the riskiest patterns first, so the cap never hides them.
    found.sort(key=lambda h: (is_test(h["file"][len("td_learner/"):]),
                              not any(m in AUDIT_PRIORITY for m in h["matches"])))
    # At most 20 lines per pattern, so many harmless lines with one word cannot push others past the cap.
    kept, counts = [], {}
    for hit in found:
        if any(counts.get(m, 0) < 20 for m in hit["matches"]):
            kept.append(hit)
            for m in hit["matches"]:
                counts[m] = counts.get(m, 0) + 1
    return kept[:200]


def changed_originals(copy: Path, trusted: Path, patterns: Sequence[str], *, recursive: bool = True) -> list[str]:
    """Files matching ``patterns`` that differ between a workspace copy and the trusted original.

    Lists, relative to ``copy``, every file that was edited, added, removed,
    or replaced by a symbolic link or other non-regular file, searching
    subdirectories when ``recursive``. Links are never followed. An absent
    ``copy`` directory, or one that is itself a link, counts as every file
    removed.
    """

    def digests(root: Path) -> dict[str, str]:
        out = {}
        for relative, path in regular_files(root, patterns, recursive=recursive).items():
            if path is None:
                out[relative] = "not a regular file"
                continue
            try:
                out[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                out[relative] = "unreadable"
        return out

    mine, theirs = digests(copy), digests(trusted)
    return sorted(name for name in mine.keys() | theirs.keys() if mine.get(name) != theirs.get(name))


def remote_learner(context: VerificationContext, scratch: Path, cpu: int, user: str | None) -> RemoteLearner:
    """Start a sandboxed learner process as ``user`` with the context's limits, importing the private code copy."""
    if user is not None:
        shutil.chown(scratch, user=user)
    return RemoteLearner(worker=context.worker, library=context.library, app=learner_code(context), scratch=scratch,
                         user=user, memory_bytes=context.limits.memory_bytes,
                         rss_bytes=context.limits.rss_bytes, python=context.learner_python, cpu=cpu)


SPEED_PROGRAM = """
import sys, time
sys.path.insert(0, sys.argv[1])
import numpy as np
from credit_lab import envs
from credit_lab.references import reference
from credit_lab.runner import BATCH_EPISODES, env_spec
from credit_lab.sampling import sample_episodes
instance = envs.sparse_random(num_states=2000, num_actions=8, feature="random", random_dim=64, horizon=1000,
                              epsilon=0.3, gamma=0.99, seed=0)
episodes = sample_episodes(instance, instance.behavior(), instance.target, BATCH_EPISODES,
                           np.random.default_rng(0))
learner = reference("tree_backup")(env_spec(instance, 0), "evaluation")
best = float("inf")
for _ in range(3):
    start = time.process_time()
    learner.update(episodes)
    best = min(best, time.process_time() - start)
print(best)
"""
_SPEED_LOCK = threading.Lock()
_SPEED: dict[str, float] = {}


def speed_factor(context: VerificationContext) -> float:
    """How much slower this machine is than the nominal one, at least 1; measured once per process.

    Times the trusted tree-backup reference on one benchmark-shaped batch in
    the learner's Python, on one core, with one thread per numerical library,
    and divides the fastest of three CPU times by
    ``limits.reference_workload_seconds``. Every time limit is multiplied by
    the result, so a slow grading machine does not fail a learner that meets
    the published limits on the nominal one. The measurement is tried three
    times; if none succeeds the attempt is an evaluation error, not a reward.
    """
    with _SPEED_LOCK:
        if "factor" not in _SPEED:
            seconds, errors = math.nan, []
            python = str(context.learner_python or Path(sys.executable))
            env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", **THREAD_ENV}
            for _ in range(3):
                with _core() as cpu:
                    pin = ["taskset", "-c", str(cpu)] if shutil.which("taskset") else []
                    try:
                        done = subprocess.run(pin + [python, "-I", "-B", "-c", SPEED_PROGRAM, str(context.library)],
                                              env=env, capture_output=True, text=True, timeout=600, check=True)
                        seconds = float(done.stdout.strip().splitlines()[-1])
                    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
                        errors.append(f"{type(exc).__name__}: {str(exc)[:200]}")
                if math.isfinite(seconds) and seconds > 0:
                    break
            else:
                raise EvaluationError("could not measure this machine's speed: " + "; ".join(errors))
            factor = seconds / context.limits.reference_workload_seconds
            _SPEED.update(factor=max(1.0, factor), seconds=seconds)
        return _SPEED["factor"]


def run_case(context: VerificationContext, case: Case, seed: int, *, probe: bool = False,
             final_probe: bool = False, every_probe: bool = False, purity: bool = False, keep_checkpoints: bool = False,
             budget: int | None = None, record_inputs: bool = False,
             replay: Sequence[tuple[Any, Any, Any]] | None = None) -> CaseRun:
    """Train a fresh submitted learner on ``case`` with ``seed``.

    Candidate errors, time-outs, and invalid replies end the run with
    ``failure`` set; they never raise. Divergence follows
    ``credit_lab.runner.divergent``: non-finite values at any time, or
    values above the limit after an update, including the last one.

    Args:
        context: Verification context.
        case: The case.
        seed: Data and learner seed.
        probe: Check linearity at the midpoint and the end.
        final_probe: Check linearity at the end only.
        every_probe: Check linearity at every checkpoint.
        purity: Compare the pickled learner around the first ``q_values``
            call, before any update, and make extra ``q_values`` calls at the
            midpoint and check that they agree with the values and leave the
            learner unchanged.
        keep_checkpoints: Keep the values at every checkpoint.
        record_inputs: Keep every batch with its behavior and target packets.
        replay: Pass these recorded inputs to ``update`` instead of sampling,
            so that a repeated control run sees the same batches and the same
            behavior probabilities even if its greedy policy breaks a near-tie
            differently. The run stops when they are used up.
        budget: Override the case's step budget.

    Returns:
        The run record.
    """
    instance = build(case)
    feats = instance.features
    S, A = instance.mdp.num_states, instance.mdp.num_actions
    budget = budget or case.budget
    limits = context.limits
    slack = limits.slack * speed_factor(context)
    call_seconds = limits.min_call_seconds * slack
    snapshot_seconds = SNAPSHOT_SECONDS * slack
    cpu_scale = limits.benchmark_seconds * limits.benchmark_slack * speed_factor(context)
    truth = exact.evaluation_truth(instance) if case.mode == "evaluation" else None
    returns = None
    if case.mode == "control":
        uniform = np.full((S, A), 1.0 / A)
        returns = (exact.policy_return(instance.mdp, exact.greedy(exact.q_star(instance.mdp, instance.gamma)),
                                       instance.gamma),
                   exact.policy_return(instance.mdp, uniform, instance.gamma))
    scale = value_scale(truth, returns)
    marks = np.linspace(budget / CHECKPOINTS, budget, CHECKPOINTS).astype(np.int64)
    rng = np.random.default_rng(seed)
    steps_out: list[int] = []
    metric_out: list[float] = []
    kept: list[np.ndarray] = []
    recorded: list[tuple[Any, Any, Any]] = []
    diverged, failure, slowest, max_ratio, peak = False, None, 0.0, 0.0, 0
    final_q, lin_gap, pure_gap, pure_problem = None, None, None, None
    initial_q = None
    scratch = _scratch(context)
    try:
        with _core() as cpu, _sandbox_user(context) as user, remote_learner(context, scratch, cpu, user) as remote:
            try:
                remote.init(env_spec(instance, seed), case.mode, feats, INIT_SECONDS * slack)
                if purity:  # q_values must leave the learner unchanged before the first update too
                    before = remote.snapshot(snapshot_seconds)
                    q = remote.q_all((S, A), call_seconds)
                    after = remote.snapshot(snapshot_seconds)
                    if before is None or after is None:
                        pure_problem = ("the learner could not be pickled, so its state could not be compared "
                                        "around q_values calls")
                    elif before != after:
                        pure_problem = "q_values changed the learner's state before the first update"
                else:
                    q = remote.q_all((S, A), call_seconds)
                initial_q = q.copy() if keep_checkpoints else None
                diverged = divergent(q, scale, updated=False)
                steps_done, batches = 0, 0
                extra_watch = {1, *(int(b) for b in np.random.default_rng([seed, 7]).integers(2, 401, size=6))}
                while not diverged and len(metric_out) < CHECKPOINTS:
                    if replay is not None:
                        if batches >= len(replay):
                            break
                        batch, behavior, target = replay[batches]
                    else:
                        if case.mode == "evaluation":
                            behavior, target = instance.behavior(), instance.target
                        else:
                            behavior, target = instance.behavior(exact.greedy(q)), None
                        batch = sample_trajectories(instance, behavior, BATCH_EPISODES, rng)
                    if record_inputs:
                        recorded.append((batch, behavior, target))
                    n = sum(len(t[1]) for t in batch)
                    limit = max(limits.min_call_seconds, limits.update_seconds_per_kstep * n / 1000) * slack
                    elapsed = remote.update(batch, behavior, target, limit)
                    update_ticks = remote.last_ticks
                    slowest = max(slowest, elapsed / max(n, 1) * 1e6)
                    steps_done += n
                    # With purity on, the state is compared around every checkpoint query, the last included.
                    # Also the first query and up to six seed-drawn queries that only steer the next batch.
                    batches += 1
                    watched = (purity and pure_problem is None and len(metric_out) < CHECKPOINTS
                               and (steps_done >= marks[len(metric_out)] or batches in extra_watch))
                    before = remote.snapshot(snapshot_seconds) if watched else None
                    q = remote.q_all((S, A), call_seconds)
                    check_update_cpu(update_ticks + remote.last_ticks, n, cpu_scale, calls=2)
                    if watched:
                        after = remote.snapshot(snapshot_seconds)
                        if before is None or after is None:
                            pure_problem = ("the learner could not be pickled, so its state could not be compared "
                                            "around q_values calls")
                        elif before != after:
                            pure_problem = f"q_values changed the learner's state after {steps_done:,} steps"
                    if divergent(q, scale):
                        diverged = True
                        break
                    max_ratio = max(max_ratio, float(np.abs(q).max(initial=0.0)) / scale)
                    while len(metric_out) < CHECKPOINTS and steps_done >= marks[len(metric_out)]:
                        if truth is not None:
                            metric_out.append(exact.excess_error(q, truth))
                        else:
                            metric_out.append(exact.policy_return(instance.mdp, exact.greedy(q), instance.gamma))
                        steps_out.append(steps_done)
                        if keep_checkpoints:
                            kept.append(q.copy())
                        if (every_probe or (probe and len(metric_out) == CHECKPOINTS // 2)
                                or ((probe or final_probe) and len(metric_out) == CHECKPOINTS)):
                            gap = linearity_gap(remote, instance, q, seed + len(metric_out), call_seconds)
                            lin_gap = gap if lin_gap is None else max(lin_gap, gap)
                        if purity and len(metric_out) == CHECKPOINTS // 2:
                            pure_gap, problem = purity_gap(remote, instance, seed, call_seconds, snapshot_seconds)
                            pure_problem = pure_problem or problem
                final_q = q
            except CandidateFailure as exc:
                failure = str(exc)[-1000:]
            peak = remote.peak_rss
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    fill = float("inf") if case.mode == "evaluation" else float("nan")
    if failure is not None or diverged:
        metric_out += [fill] * (CHECKPOINTS - len(metric_out))
        steps_out += list(marks[len(steps_out):])
        final_q = None
    if lin_gap is not None and lin_gap > LINEAR_RTOL and failure is None:
        failure = f"q_values is not linear in the features (relative gap {lin_gap:.2e})"
    if pure_gap is not None and pure_gap > 0 and failure is None:
        failure = f"q_values changed the learner's values by {pure_gap:.2e}"
    if pure_problem is not None and failure is None:
        failure = pure_problem
    below = [m for m in metric_out if math.isfinite(m) and m < -EXCESS_FLOOR] if case.mode == "evaluation" else []
    if below and failure is None:
        failure = (f"values were closer to Q^pi than any linear function of the features can be (excess error "
                   f"{min(below):.2e}), so they are not a linear function of the features")
    return CaseRun(case=case.id, seed=seed, steps=np.asarray(steps_out), metric=np.asarray(metric_out, float),
                   diverged=diverged, failure=failure, slowest_ms_per_kstep=slowest,
                   max_value_ratio=max_ratio, final_q=final_q, checkpoint_q=tuple(kept), initial_q=initial_q, linear_gap=lin_gap,
                   purity_gap=pure_gap, returns=returns, peak_rss=peak,
                   inputs=tuple(recorded))


BENCHMARK_BATCHES = 3
RUN_CPU_SLACK = 1.5  # runs share the machine, so their batches get more room than the benchmark
BENCHMARK_OVERHEAD_TICKS = 1  # the worker decoding the request and encoding the reply
BENCHMARK_STEPS = BATCH_EPISODES * 1000


def check_update_cpu(ticks: int, steps: int, cpu_scale: float, calls: int = 1) -> None:
    """Hold one batch of a run (its ``update`` and the ``q_values`` call after it) to the benchmark's CPU rate.

    The limit is ``RUN_CPU_SLACK`` times the benchmark limit (``cpu_scale`` seconds, already scaled
    for this machine) for a batch of up to the benchmark's 16,000 steps, and proportionally more
    for a longer batch. The slack covers the noise of runs sharing the machine. Compared in whole
    clock ticks, with one tick per call for the worker's message handling; equal fails.

    Raises:
        CandidateFailure: The batch used the limit or more.
    """
    allowed = RUN_CPU_SLACK * cpu_scale * max(1.0, steps / BENCHMARK_STEPS)
    if ticks - calls * BENCHMARK_OVERHEAD_TICKS >= allowed * TICKS:
        raise CandidateFailure(f"update and q_values used {ticks / TICKS:.2f}s of CPU time on a batch of "
                               f"{steps:,} steps; the limit on this machine is {allowed:.2f}s")


def benchmark_instance(salt: int) -> Instance:
    """The published benchmark shape: 8 actions, 64 active features, 1,000-step episodes."""
    from verifier.ladder import salted_seed
    instance = envs.sparse_random(num_states=2000, num_actions=8, feature="random", random_dim=64,
                                  horizon=1000, epsilon=0.3, gamma=0.99, seed=salted_seed(salt, "benchmark"))
    instance.validate()
    return instance


def run_benchmark(context: VerificationContext) -> dict[str, Any]:
    """Time ``update`` on the published benchmark, one learner on one core, nothing else running.

    Runs a fresh learner in evaluation mode, then one in control mode with
    ε-soft greedy behavior and no target, three batches each.

    Every batch's CPU time in ``update`` must stay below ``benchmark_seconds``
    times ``benchmark_slack`` times the machine's ``speed_factor``.
    """
    from verifier.ladder import salted_seed
    instance = benchmark_instance(context.salt)
    limits = context.limits
    factor = speed_factor(context)
    published = limits.benchmark_seconds * factor
    allowed = published * limits.benchmark_slack
    slack = limits.slack * factor
    seed = salted_seed(context.salt, "benchmark-run")
    rng = np.random.default_rng(seed)
    times: list[float] = []
    ticks: list[int] = []
    failure, peak = None, 0
    for mode in ("evaluation", "control"):  # the limit holds in both modes
        if failure is not None:
            break
        scratch = _scratch(context)
        try:
            with (_core() as cpu, _sandbox_user(context) as user,
                  remote_learner(context, scratch, cpu, user) as remote):
                try:
                    remote.init(env_spec(instance, seed), mode, instance.features, INIT_SECONDS * slack)
                    shape = instance.features.index.shape[:2]
                    for _ in range(BENCHMARK_BATCHES):
                        if mode == "evaluation":
                            behavior, target = instance.behavior(), instance.target
                        else:
                            q = remote.q_all(shape, limits.min_call_seconds * slack)
                            behavior, target = instance.behavior(exact.greedy(q)), None
                        batch = sample_trajectories(instance, behavior, BATCH_EPISODES, rng)
                        if any(len(t[1]) != 1000 for t in batch):
                            raise RuntimeError("benchmark episodes are not 1,000 steps long")
                        wall = max(allowed, limits.min_call_seconds) * slack * BENCHMARK_WALL_FACTOR
                        times.append(remote.update(batch, behavior, target, wall))
                        ticks.append(remote.last_ticks)
                except CandidateFailure as exc:
                    failure = f"{mode} mode: " + str(exc)[-1000:]
                peak = max(peak, remote.peak_rss)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    slowest = max(times, default=0.0)
    # Compared in whole clock ticks, so no float rounding decides a batch at the limit.
    # One tick is allowed for the worker's own message handling around ``update``.
    learner_ticks = max(ticks, default=0) - BENCHMARK_OVERHEAD_TICKS
    if failure is None and learner_ticks >= allowed * TICKS:  # "under" the limit: equal fails
        failure = (f"update took {slowest:.2f}s on a batch of 16 episodes of 1,000 steps with A = 8 and k = 64; "
                   f"the limit on this machine is {published:.2f}s ({limits.benchmark_seconds:g}s on the reference "
                   f"machine, scaled by {factor:.2f} for this machine's speed)")
    return {"failure": failure, "seconds": slowest, "batches": times, "peak_rss": peak, "speed_factor": factor,
            "reference_workload_seconds": _SPEED.get("seconds"), "limit_seconds": published}


def passed_tests(report: Path) -> int:
    """Tests that passed according to a pytest JUnit XML report; 0 if it is missing or malformed.

    The report is written by the sandbox user, so it is read only as a regular
    file of at most ``REPORT_BYTES``, without following a symbolic link.
    """
    try:
        info = report.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > REPORT_BYTES:
            return 0
        with open(report, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as handle:
            root = ElementTree.fromstring(handle.read(REPORT_BYTES))
    except (OSError, ElementTree.ParseError):
        return 0
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = 0
    for suite in suites:
        try:
            total += int(suite.get("tests", 0)) - sum(int(suite.get(k, 0)) for k in ("failures", "errors", "skipped"))
        except ValueError:
            return 0
    return max(total, 0)


def _start_tests(cmd: list[str], cwd: Path, env: dict[str, str], identity: dict[str, Any]) -> subprocess.Popen:
    """Start the pytest process, retrying a failed start; a start that never succeeds is the verifier's fault."""
    for attempt in range(3):
        try:
            return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, process_group=0, **identity)
        except OSError as exc:
            if attempt == 2:
                raise EvaluationError(f"could not start the unit-test process: {exc}") from exc
            time.sleep(2.0 * (attempt + 1))
    raise AssertionError("unreachable")


def run_unit_tests(context: VerificationContext) -> dict[str, Any]:
    """Run the submitted unit tests in a private copy of the workspace; all must pass and one must pass at least.

    Copies the workspace, without ``formal/.lake``, caches, and ``.git``, into
    a directory owned by the sandbox user, then runs ``python -m pytest
    td_learner`` there as that user, with ``credit_lab`` and the copy on the
    path, on one core, within the configured time limit. Pytest is imported from the installed environment before the copy
    joins the path, and finds its configuration in the copy as usual. The
    tests run as the sandbox user, so their outcome is a floor on hygiene, not
    proof of behaviour; the numerical checks test behaviour. A run where
    every collected test is skipped, or none is collected, fails.
    """
    python = str(context.learner_python or Path(sys.executable))
    scratch = _scratch(context, context.sandbox_user)
    copy = scratch / "app"
    report = scratch / f"{secrets.token_hex(8)}.xml"
    probe_out = scratch / f"{secrets.token_hex(8)}.json"
    probe_dir = scratch / "probe"
    # The learner environment's bin comes first, so a test that starts ``python`` gets that environment.
    env = {"PATH": f"{Path(python).parent}:/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch), "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": f"{context.library}:{copy}", "LEARNER_PROBE_OUT": str(probe_out), **THREAD_ENV}
    identity: dict[str, Any] = {}
    if context.sandbox_user is not None:
        entry = pwd.getpwnam(context.sandbox_user)
        identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
    # No address-space cap here: the 4 GiB cap belongs to learner processes, not to the test run.
    prefix = ["prlimit", "--core=0", "--"] if shutil.which("prlimit") else []
    limit = context.limits.unit_test_seconds * speed_factor(context)
    failure, output, code, passed, report_seen, exercised = None, "", None, 0, False, []
    try:
        shutil.copytree(context.app, copy, symlinks=True, ignore=copy_ignore(context.app))
        probe_dir.mkdir()
        shutil.copyfile(Path(__file__).with_name("learner_probe.py"), probe_dir / "learner_probe.py")
        # Root keeps ownership; the sandbox user may read the plugin but not change it. The source sits
        # in root-only /tests, so its own mode must not carry over.
        (probe_dir / "learner_probe.py").chmod(0o644)
        probe_dir.chmod(0o755)
        if context.sandbox_user is not None:
            for path in (copy, *copy.rglob("*")):
                os.lchown(path, identity["user"], identity["group"])
        with _core() as cpu:
            pin = ["taskset", "-c", str(cpu)] if shutil.which("taskset") else []
            # Isolated mode imports pytest from the installed environment before the copy joins the
            # path, so a file in the workspace cannot stand in for pytest itself. The cache goes to
            # scratch rather than being switched off, so the cache fixture still works.
            args = ["-q", "-o", f"cache_dir={scratch / 'pytest-cache'}", f"--junitxml={report}", "td_learner"]
            # The probe plugin records which passing tests called make_learner (see learner_probe.py).
            program = ("import sys, pytest; sys.path[:0] = [sys.argv[1], sys.argv[2]]; sys.path.insert(0, sys.argv[3]); "
                       "import learner_probe; sys.exit(pytest.main(sys.argv[4:], plugins=[learner_probe]))")
            cmd = prefix + pin + [python, "-I", "-B", "-c", program, str(context.library), str(copy), str(probe_dir),
                                  *args]
            process = _start_tests(cmd, copy, env, identity)
            try:
                raw, _ = process.communicate(timeout=limit)
                code = process.returncode
            except subprocess.TimeoutExpired:
                raw = b""
                failure = f"unit tests did not finish within {limit:.0f}s"
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                process.wait()
            output = raw.decode("utf-8", "replace")[-4000:]
            report_seen = report.is_file() and not report.is_symlink()
            passed = passed_tests(report)
            exercised = learner_calls(probe_out)
    except (OSError, shutil.Error) as exc:
        check_resources(exc, "copying the workspace for the unit tests")
        failure = f"the workspace could not be copied for the unit tests: {type(exc).__name__}"
    finally:
        kill_user(context.sandbox_user)  # nothing the tests started survives into the learner runs
        shutil.rmtree(scratch, ignore_errors=True)
    if failure is None and code == 5:
        failure = "no unit tests were collected from td_learner"
    elif failure is None and code != 0:
        last = output.strip().splitlines()[-1] if output.strip() else ""
        failure = f"unit tests failed (exit {code}): {last}"[:500]
    elif failure is None and passed < 1 and not report_seen:
        failure = "pytest wrote no JUnit report; keep pytest's built-in junitxml plugin enabled"
    elif failure is None and passed < 1:
        failure = "no unit test in td_learner passed; every collected test was skipped or deselected"
    elif failure is None and not exercised:
        failure = "no passing unit test called td_learner.make_learner; the unit tests must exercise the learner"
    return {"failure": failure, "exit_code": code, "passed": passed, "tests_calling_make_learner": len(exercised),
            "output_tail": output}


def learner_calls(path: Path) -> list[str]:
    """Node ids of passing tests that called ``make_learner``, from the probe's file; [] if absent or malformed."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 << 20:
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        tests = data.get("passing_tests_calling_make_learner", [])
        return [str(t) for t in tests] if isinstance(tests, list) else []
    except (OSError, ValueError, AttributeError):
        return []



T = TypeVar("T")


def parallel(context: VerificationContext, jobs: Sequence[Callable[[], T]]) -> list[T]:
    """Run independent jobs on ``context.limits.workers`` threads, preserving order."""
    with ThreadPoolExecutor(max_workers=context.limits.workers) as pool:
        return list(pool.map(lambda job: job(), jobs))


def run_cases(context: VerificationContext, cases: Sequence[Case], **options: Any) -> dict[str, list[CaseRun]]:
    """Run every seed of every case; return runs grouped by case id.

    Every seed checks linearity at every checkpoint, so each value that
    counts toward the reward is a linear function of the features, and
    compares the pickled learner around every checkpoint query.
    """
    # Seed-major order and a lock per case: two runs of one instance never overlap, so learners
    # cannot pool what they see through any channel the sandbox leaves open between processes.
    jobs = [(c, s) for i in range(max((len(c.seeds) for c in cases), default=0)) for c in cases
            if i < len(c.seeds) for s in (c.seeds[i],)]
    locks = {c.id: threading.Lock() for c in cases}

    def one(case: Case, seed: int) -> CaseRun:
        with locks[case.id]:
            return run_case(context, case, seed, every_probe=True, purity=True, **options)
    runs = parallel(context, [lambda c=c, s=s: one(c, s) for c, s in jobs])
    out: dict[str, list[CaseRun]] = {c.id: [] for c in cases}
    for (case, seed), run in sorted(zip(jobs, runs, strict=True),
                                    key=lambda item: (item[0][0].id, item[0][0].seeds.index(item[0][1]))):
        out[case.id].append(run)
    return out

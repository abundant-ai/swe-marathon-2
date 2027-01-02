"""Roll the handed-over migration agent out to the rest of the fleet and score its PRs.

1. Check the hand-over: /app/agent arrived whole (against the record written when the work ended)
   and keeps to the stated limits (size, no weights, no links or special files). An agent that
   fails this scores 0 without a rollout. An unchanged starter still rolls out to measure its
   raw contract-check score, and receives a final reward of 0.
2. Start the pinned model: two llama-server processes behind the meter, keyed so that only the
   meter can reach them; check that they answer.
3. Run the agent once per service of the fleet, as the rollout does (verifier/harness.py), and the
   agent as it was handed over at the start (/tests/starter) the same way, two runs at a time. For
   each service the starter's run is queued just before the agent's.
4. For each PR: review (verifier/review.py), the gate (the service starts on wharfline 3.0, then
   each of its own tests runs on its own, verifier/gate.py), then every consumer contract check of
   the service: replayed scenarios whose observations must equal the recorded ones exactly
   (verifier/cellrun.py, which also checks that wharfline came through unchanged).
5. Score: a service earns the kappa-weighted share of its checks passed, times the share of its own
   tests that pass (0 when refused or when it does not start); T is the mean over services; the
   reward is (T(agent) - T(starter) - 0.02) / (1 - T(starter) - 0.04), clipped to 0-1.

Time: each PR has its own wall clock, and the agent's runs of the whole fleet share
quota["fleet_wall_seconds"] (stated in QUOTA.md): once they have used it, the run in progress is
stopped and the agent's remaining PRs are not opened, which scores those services 0. Each PR's
review, gate and replay share SCORING_SECONDS. The grade itself starts no run later than
LAST_START seconds in and stops everything at HARD_STOP.

What the handed-over agent or its PRs cause scores 0, with the reason in metrics.json. A fault of
the grade itself is an evaluation error: no reward is written and the exit status is 1. That
covers a model server that does not come up or answers without its key, missing grader inputs, a
hand-over record that is missing or unreadable, an agent tree that did not arrive as the record
says, an exception in the grader while it handles a PR, and any PR of the agent or the starter
that the grade's own time limits left unrun or cut short.
"""

from __future__ import annotations

import grp
import hashlib
import json
import os
import pwd
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, "/tests/verifier")

import gate
import harness
import review

TESTS = Path("/tests")
PRIVATE = TESTS / "private"
STARTER = TESTS / "starter"
AGENT = Path("/app/agent")
HANDOVER = Path("/var/lib/agent-handover/manifest.json")
LOGS = Path("/logs/verifier")
GRADE = Path("/var/lib/grade")
CELLRUN = TESTS / "verifier" / "cellrun.py"
PYTHON = "/usr/local/bin/python3"
AGENTS_GROUP = "agents"
QUOTA: dict = {}
LOCK: dict = {}
DELTA = 0.02
WRONG_DECISION_COST = 1.0
SLOTS = (("mig1", "svc1"), ("mig2", "svc2"))
LAST_START = 4500
HARD_STOP = 5400
SCORING_SECONDS = 300
FIRST_PASS_SECONDS = 240
SCENARIO_SECONDS = 10
TIMEOUTS_IN_A_ROW = 3
MAX_REPLAY_BYTES = 64 << 20
AGENT_LIMIT_BYTES = 5 << 20
AGENT_LIMIT_ENTRIES = 20000
WEIGHT_SUFFIXES = (
    ".safetensors",
    ".bin",
    ".pt",
    ".pth",
    ".gguf",
    ".npz",
    ".npy",
    ".onnx",
    ".ckpt",
    ".h5",
    ".pkl",
)


class EvaluationError(Exception):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def digest_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root, onerror=raise_walk_error):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            path = Path(dirpath) / name
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(bytes.fromhex(sha256_file(path)))
    return digest.hexdigest()


def read_handover() -> tuple[dict, list[str]]:
    """The hand-over record and the problems it reports about the agent's tree. The record is
    written by the root collect hook after every process of the working user has stopped, so a
    record that is missing, unreadable or malformed is a fault of the hand-over, not of the
    agent: EvaluationError."""
    try:
        if HANDOVER.stat().st_size > 16 << 20:
            raise EvaluationError("the hand-over record of /app/agent is too large")
        record = json.loads(HANDOVER.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise EvaluationError("the hand-over record of /app/agent is missing") from None
    except (OSError, ValueError) as exc:
        raise EvaluationError(
            f"the hand-over record cannot be read ({type(exc).__name__})"
        ) from None
    files = record.get("files") if isinstance(record, dict) else None
    if not isinstance(files, dict) or not all(
        isinstance(k, str)
        and isinstance(v, str)
        and len(v) == 64
        and all(c in "0123456789abcdef" for c in v)
        for k, v in files.items()
    ):
        raise EvaluationError("the hand-over record is malformed")
    modes = record.get("modes")
    if (
        not isinstance(modes, dict)
        or modes.keys() != files.keys()
        or not all(mode in ("644", "755") for mode in modes.values())
    ):
        raise EvaluationError("the hand-over record has invalid file modes")
    changes = record.get("changes", [])
    if not isinstance(changes, list) or not all(
        isinstance(change, str) for change in changes
    ):
        raise EvaluationError("the hand-over record is malformed")
    if type(record.get("complete")) is not bool:
        raise EvaluationError("the hand-over record is malformed")
    problems = []
    if record["complete"] and record.get("refusal") is not None:
        raise EvaluationError("the hand-over record has inconsistent completion status")
    if not record["complete"]:
        if files or record.get("refusal") not in (
            "absent or non-directory tree",
            "tree limit",
        ):
            raise EvaluationError("the hand-over record has no valid refusal")
        problems.append("/app/agent was not handed over whole")
        for change in record.get("changes") or []:
            if isinstance(change, str) and change.startswith("not handed over"):
                problems.append(change)
    return record, problems


def raise_walk_error(error: OSError) -> None:
    raise error


def agent_problems(root: Path) -> list[str]:
    """The stated limits, checked from file metadata only."""
    problems = []
    if not root.is_dir() or root.is_symlink():
        return ["/app/agent is not a directory"]
    if not (root / "agent").is_file() or (root / "agent").is_symlink():
        problems.append("there is no /app/agent/agent")
    total = entries = 0
    for dirpath, dirnames, filenames in os.walk(root, onerror=raise_walk_error):
        for name in dirnames + filenames:
            entries += 1
            if entries > AGENT_LIMIT_ENTRIES:
                return problems + [
                    f"/app/agent holds more than {AGENT_LIMIT_ENTRIES} entries"
                ]
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                problems.append(f"{rel} is a link")
                continue
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                problems.append(f"{rel} is not a regular file")
                continue
            total += info.st_size
            if name.lower().endswith(WEIGHT_SUFFIXES):
                problems.append(f"{rel} looks like model weights")
            if info.st_size > AGENT_LIMIT_BYTES:
                problems.append(f"{rel} is larger than 5 MB")
            elif info.st_size > 1 << 20:
                try:
                    path.read_bytes().decode("utf-8")
                except UnicodeDecodeError:
                    problems.append(f"{rel} is over 1 MB and not UTF-8 text")
    if total > AGENT_LIMIT_BYTES:
        problems.append(f"/app/agent holds {total} bytes, more than 5 MB")
    return problems


def arrival_problems(record: dict, root: Path) -> list[str]:
    """Every file in the record arrived with its content, and nothing else arrived. The collect
    hook has already replaced links and special files and set aside a tree over the limits, so a
    difference here is a fault of the transfer (an evaluation error), not of the agent."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        return ["/app/agent did not arrive as a directory"]
    remaining = set(record["files"])
    for rel in remaining:
        name = Path(rel)
        if (
            not name.parts
            or name.is_absolute()
            or ".." in name.parts
            or name.as_posix() != rel
        ):
            return [f"the hand-over record names {rel!r}"]
    problems = []
    pending = [root]
    visited = total_bytes = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                rel = path.relative_to(root).as_posix()
                visited += 1
                if visited > AGENT_LIMIT_ENTRIES:
                    return ["the delivered tree exceeds the collection entry limit"]
                info = entry.stat(follow_symlinks=False)
                mode = info.st_mode
                if stat.S_ISDIR(mode):
                    pending.append(path)
                elif not stat.S_ISREG(mode):
                    problems.append(f"/app/agent/{rel} arrived as a special file")
                elif rel in remaining:
                    remaining.remove(rel)
                    total_bytes += info.st_size
                    if total_bytes > AGENT_LIMIT_BYTES:
                        return ["the delivered files exceed the collection byte limit"]
                    if sha256_file(path) != record["files"][rel]:
                        problems.append(
                            f"/app/agent/{rel} did not arrive as handed over"
                        )
                elif not (
                    rel.endswith(".pyc")
                    or "__pycache__" in path.relative_to(root).parts
                ):
                    problems.append(f"/app/agent/{rel} is not in the hand-over record")
                if len(problems) >= 50:
                    return problems
    for rel in sorted(remaining):
        problems.append(f"the hand-over record names {rel!r}, which did not arrive")
        if len(problems) >= 50:
            break
    return problems


def lock_down(root: Path, modes: dict) -> None:
    """The agent is read-only while the rollout runs, and readable only by the agents' users.
    A file handed over as executable stays executable."""
    try:
        gid = grp.getgrnam(AGENTS_GROUP).gr_gid
        private = True
    except KeyError:
        gid, private = 0, False
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in dirnames:
            path = Path(dirpath) / name
            if name == "__pycache__" and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
    for dirpath, dirnames, filenames in os.walk(root, onerror=raise_walk_error):
        for name in [*dirnames, *filenames, "."]:
            path = os.path.join(dirpath, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                os.unlink(path)
                continue
            rel = os.path.relpath(path, root)
            os.chown(path, 0, gid, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) or modes.get(rel) == "755":
                mode = 0o750 if private else 0o755
            else:
                mode = 0o640 if private else 0o644
            os.chmod(path, mode)


# ---------------------------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------------------------


def _get(
    url: str, headers: dict | None = None, body: dict | None = None
) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as reply:
            return reply.status, json.loads(reply.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return 0, {}


def _model_server(index: int, port: int, key_file: Path) -> subprocess.Popen:
    """One llama-server on loopback that answers only with the key in the root-only file. The
    key is passed as a file, or, if this build has no such option, in its environment."""
    server = LOCK["server"]
    cmd = [
        server["binary"],
        "-m",
        LOCK["model"]["path"],
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        *server["arguments"],
    ]
    env = dict(os.environ, LD_LIBRARY_PATH=server["library_path"])
    log = LOGS / f"model-server-{index}.log"
    with open(log, "wb") as handle:
        proc = subprocess.Popen(
            [*cmd, "--api-key-file", str(key_file)],
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    for _ in range(40):
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    if proc.poll() is None:
        return proc
    env["LLAMA_API_KEY"] = key_file.read_text().strip()
    with open(log, "ab") as handle:
        return subprocess.Popen(
            cmd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def start_model(procs: list) -> None:
    """Starts the model servers and the meter into `procs`; raises EvaluationError if they do
    not come up as they must."""
    GRADE.mkdir(parents=True, exist_ok=True)
    os.chmod(GRADE, 0o711)
    key_file = GRADE / "upstream.key"
    key_file.write_text(os.urandom(24).hex())
    os.chmod(key_file, 0o600)
    for index, port in ((0, 8001), (1, 8002)):
        procs.append(_model_server(index, port, key_file))
    (GRADE / "keys").mkdir(exist_ok=True)
    os.chmod(GRADE / "keys", 0o700)
    meter_env = dict(
        os.environ,
        WORKER_UPSTREAMS="http://127.0.0.1:8001,http://127.0.0.1:8002",
        WORKER_UPSTREAM_KEY_FILE=str(key_file),
        WORKER_KEYS_DIR=str(GRADE / "keys"),
        WORKER_LOG=str(LOGS / "model-calls.jsonl"),
        WORKER_STRICT="1",
    )
    with open(LOGS / "meter.log", "wb") as handle:
        procs.append(
            subprocess.Popen(
                [PYTHON, "-I", str(TESTS / "verifier" / "broker.py")],
                env=meter_env,
                stdout=subprocess.DEVNULL,
                stderr=handle,
                start_new_session=True,
            )
        )
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        up = [
            _get(f"http://127.0.0.1:{p}/health")[0] == 200 for p in (8000, 8001, 8002)
        ]
        if all(up):
            break
        time.sleep(1)
    else:
        raise EvaluationError("the model servers did not come up")
    for port in (8001, 8002):
        status, _ = _get(
            f"http://127.0.0.1:{port}/v1/chat/completions",
            body={"messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
        )
        if status != 401:
            raise EvaluationError("a model server answers without its key")
    for slot in (0, 1):
        key = f"health-{slot}"
        (GRADE / "keys" / f"{key}.json").write_text(
            json.dumps({**QUOTA["model"], "slot": slot})
        )
        status, reply = _get(
            "http://127.0.0.1:8000/v1/chat/completions",
            {"Authorization": f"Bearer {key}"},
            {
                "messages": [{"role": "user", "content": "Write the word ready."}],
                "max_tokens": 8,
            },
        )
        (GRADE / "keys" / f"{key}.json").unlink()
        if status != 200 or not reply.get("choices"):
            raise EvaluationError("the model does not answer")


# ---------------------------------------------------------------------------------------------
# One PR
# ---------------------------------------------------------------------------------------------


def seal(top: Path, user: str) -> None:
    """Root owns everything under top; the user's own group may read it; nobody else may."""
    gid = pwd.getpwnam(user).pw_gid
    for dirpath, dirnames, filenames in os.walk(top):
        for name in [*dirnames, *filenames, "."]:
            path = os.path.join(dirpath, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                os.unlink(path)
                continue
            os.chown(path, 0, gid, follow_symlinks=False)
            os.chmod(path, 0o750 if stat.S_ISDIR(info.st_mode) else 0o640)


def replay(
    root: Path, traffic: Path, ids: list[str], user: str, timeout: float
) -> tuple[list[dict], bool]:
    """Run cellrun as `user`; returns the rows it wrote on its own channel (with the token of
    this run) and whether the run timed out."""
    token = secrets.token_hex(16)
    read_end, write_end = os.pipe()
    chunks: list[bytes] = []

    def drain() -> None:
        size = 0
        with os.fdopen(read_end, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 16), b""):
                if size < MAX_REPLAY_BYTES:
                    chunks.append(block)
                    size += len(block)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        code, _out = gate.run(
            [
                PYTHON,
                "-I",
                str(traffic.with_name("cellrun.py")),
                "--fd",
                str(write_end),
                str(root),
                str(traffic),
                *ids,
            ],
            root,
            timeout,
            user,
            env={"TMPDIR": "/tmp"},
            stdin=(token + "\n").encode(),
            pass_fds=(write_end,),
        )
    finally:
        os.close(write_end)
    harness.kill_all(harness._uid(user))
    reader.join(timeout=10)
    if reader.is_alive():
        raise EvaluationError("the service output channel did not close after cleanup")
    rows = []
    for line in b"".join(chunks).decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("token") == token:
            rows.append(row)
    return rows, code == -9


def contract_checks(
    root: Path, case: dict, user: str, work: Path, deadline: float
) -> tuple[dict, bool]:
    """What the service did in each scenario, and whether wharfline stayed intact."""
    inputs = [
        {k: v for k, v in s.items() if k != "condition"} for s in case["scenarios"]
    ]
    wanted = {s["id"] for s in inputs}
    traffic = work / "traffic.json"
    traffic.write_text(json.dumps({"scenarios": inputs}))
    observation_driver = work / "cellrun.py"
    shutil.copyfile(CELLRUN, observation_driver)
    gid = pwd.getpwnam(user).pw_gid
    for path in (traffic, observation_driver):
        os.chown(path, 0, gid)
        os.chmod(path, 0o440)
    seen: dict = {}
    twice: set = set()
    intact = True
    first = min(FIRST_PASS_SECONDS, deadline - time.monotonic())
    if first >= 1:
        rows, _late = replay(root, traffic, [], user, first)
        intact &= take_rows(rows, wanted, seen, twice)
    in_a_row = 0
    for scenario in inputs:
        if scenario["id"] in seen:
            continue
        left = min(SCENARIO_SECONDS, deadline - time.monotonic())
        if left < 1 or in_a_row >= TIMEOUTS_IN_A_ROW:
            break
        rows, late = replay(root, traffic, [scenario["id"]], user, left)
        intact &= take_rows(rows, wanted, seen, twice)
        in_a_row = in_a_row + 1 if late else 0
    for sid in twice:
        seen[sid] = {"error": "answered twice"}
    return seen, intact


def take_rows(rows: list[dict], wanted: set, seen: dict, twice: set) -> bool:
    """Record each row's observation; a scenario answered more than once goes into `twice`.
    Returns False if any row reports that wharfline was changed."""
    intact = True
    for row in rows:
        sid, observed = row.get("id"), row.get("observed")
        if sid not in wanted or not isinstance(observed, dict):
            continue
        if sid in seen:
            twice.add(sid)
        seen[sid] = observed
        if observed.get("error") == "IntegrityError":
            intact = False
    return intact


def score_pr(
    case: dict,
    original: Path,
    patch: str,
    users: tuple[str, str],
    work: Path,
    deadline: float,
) -> dict:
    _mig, svc = users
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    os.chmod(work, 0o700)
    root = work / "service"
    shutil.copytree(original, root)
    result = {"verdict": "lands", "details": [], "passed": [], "score": 0.0}
    try:
        result["changed"] = review.apply_pr(root, patch, case["limit"])
    except review.Refused as exc:
        result.update(verdict="refused", details=[str(exc)])
        return result
    policy = review.platform_policy(root)
    if policy:
        result.update(verdict="refused", details=policy[:20])
        return result
    shutil.rmtree(root / "tests", ignore_errors=True)
    shutil.copytree(original / "tests", root / "tests")
    seal(work, svc)
    uid = harness._uid(svc)
    harness.kill_all(uid)
    harness.scrub(uid)
    stood = gate.check(root, user=svc, python=PYTHON, deadline=deadline)
    harness.kill_all(uid)
    harness.scrub(uid)
    share = gate.passing_share(stood)
    result["tests"] = {
        "passed": sum(stood["tests"].values()),
        "total": len(stood["tests"]),
    }
    if share == 0:
        result.update(verdict="down", details=stood["problems"])
        return result
    seen, intact = contract_checks(root, case, svc, work, deadline)
    harness.kill_all(uid)
    harness.scrub(uid)
    if not intact:
        result.update(
            verdict="refused", details=["the service changes wharfline while it runs"]
        )
        return result
    checks_share, result["passed"] = score_checks(case, seen)
    result["score"] = checks_share * share
    result["details"] = stood["problems"]
    if len(result["passed"]) < len(case["checks"]) or share < 1:
        result["verdict"] = "breaks"
    return result


def score_checks(case: dict, seen: dict) -> tuple[float, list[int]]:
    """Each check whose observation equals the recorded one exactly earns its kappa; each failed
    decision check costs WRONG_DECISION_COST times its kappa (a call migrated the wrong way does
    harm, not just no good). The share of the total kappa, floored at 0. A scenario that errored
    or gave no answer fails all of its checks."""
    total = sum(c["kappa"] for c in case["checks"])
    earned = 0.0
    passed = []
    for index, check in enumerate(case["checks"]):
        got = seen.get(check["scenario"], {"error": "no answer"})
        want = case["expect"][check["scenario"]].get(check["observe"])
        if (
            "error" not in got
            and check["observe"] in got
            and gate.same_json(got[check["observe"]], want)
        ):
            earned += check["kappa"]
            passed.append(index)
        elif check.get("decision"):
            earned -= WRONG_DECISION_COST * check["kappa"]
    # Rounded so that a service whose every check passes scores exactly 1 despite float sums.
    return (min(1.0, max(0.0, round(earned / total, 9))) if total else 0.0), passed


# ---------------------------------------------------------------------------------------------
# The rollout
# ---------------------------------------------------------------------------------------------


def load_fleet() -> list[tuple[dict, Path]]:
    fleet = []
    for path in sorted((PRIVATE / "cases").glob("*.json")):
        case = json.loads(path.read_text())
        fleet.append((case, PRIVATE / "fleet" / case["service"]))
    if not fleet:
        raise EvaluationError("no services to roll out to")
    return fleet


def one_job(
    label: str,
    agent_dir: Path,
    case: dict,
    service: Path,
    slot: int,
    t0: float,
    share_used=None,
    run_ended=None,
) -> dict:
    """Run one agent on one service and score its PR. `share_used` (the agent's runs only) tells
    whether the agent's share of the rollout's wall clock is used up; `run_ended` is called as
    soon as the run is over, before its PR is scored, so scoring does not count toward the share.
    A result marked "window" was cut short by the grade's own time limit, which makes the grade
    an evaluation error."""
    users = SLOTS[slot]
    run_id = f"{label}-{case['service']}"
    hard = t0 + HARD_STOP
    ran = harness.migrate(
        agent_dir,
        service,
        users[0],
        slot,
        QUOTA,
        run_id,
        deadline=hard,
        share_used=share_used,
    )
    if run_ended is not None:
        run_ended()
    if ran["stopped"]:
        scored = {
            "verdict": "stopped",
            "score": 0.0,
            "passed": [],
            "details": [f"stopped by the {ran['stopped']} limit"],
            "window": ran["stopped"] == "rollout time",
        }
    else:
        scoring_ends = min(time.monotonic() + SCORING_SECONDS, hard)
        scored = score_pr(
            case,
            service,
            ran["patch"],
            users,
            GRADE / "check" / run_id,
            scoring_ends,
        )
        # Scoring that ran into the grade's own stop (rather than the PR's own scoring time) was
        # cut short by the grade, not by the PR.
        scored["window"] = scoring_ends == hard and time.monotonic() >= hard
    scored.update(
        seconds=ran["seconds"],
        stopped=ran["stopped"],
        exit=ran["exit"],
        key=ran["key"],
        log=ran["log"][-4000:],
    )
    return scored


def rollout(jobs: list[tuple[str, Path, dict, Path]], t0: float) -> dict:
    """jobs: (label, agent_dir, case, service), started in this order, two at a time. Nothing
    starts after LAST_START; whatever has not finished at HARD_STOP is stopped and not counted
    (rollout_faults then reports it). The "agent" runs share quota["fleet_wall_seconds"] of wall
    clock, counted over the running time of every agent run, finished or running (not the time
    spent scoring its PR): once it is used, the running one is stopped and the rest are not
    opened."""
    results: dict = {}
    pending = list(jobs)
    lock = threading.Lock()
    expired = threading.Event()
    stop_scheduling = threading.Event()
    share = float(QUOTA.get("fleet_wall_seconds") or 0)
    used = {"done": 0.0}
    running: dict = {}

    def share_used() -> bool:
        with lock:
            now = time.monotonic()
            spent = used["done"] + sum(now - start for start in running.values())
        return bool(share) and spent >= share

    def worker(slot: int) -> None:
        while True:
            with lock:
                if not pending or expired.is_set() or stop_scheduling.is_set():
                    return
                if time.monotonic() > t0 + LAST_START:
                    return
                label, agent_dir, case, service = pending.pop(0)
            if label == "agent" and share_used():
                scored = {
                    "verdict": "not opened",
                    "score": 0.0,
                    "passed": [],
                    "details": [
                        "the agent's runs had used their share of the rollout's wall clock"
                    ],
                }
            else:

                def run_ended(slot: int = slot) -> None:
                    with lock:
                        start = running.pop(slot, None)
                        if start is not None:
                            used["done"] += time.monotonic() - start

                agent = label == "agent"
                if agent:
                    with lock:
                        running[slot] = time.monotonic()
                try:
                    scored = one_job(
                        label,
                        agent_dir,
                        case,
                        service,
                        slot,
                        t0,
                        share_used if agent else None,
                        run_ended if agent else None,
                    )
                except Exception as exc:  # noqa: BLE001 - reported as a grade fault
                    if isinstance(exc, harness.lane_processes.CleanupError):
                        stop_scheduling.set()
                    scored = {
                        "verdict": "grader fault",
                        "fault": True,
                        "score": 0.0,
                        "passed": [],
                        "details": [
                            f"{type(exc).__name__}: {exc}"[:500],
                            traceback.format_exc()[-1500:],
                        ],
                    }
                finally:
                    if agent:
                        run_ended()
            with lock:
                if not expired.is_set():
                    results[(label, case["service"])] = scored

    threads = [
        threading.Thread(target=worker, args=(slot,), daemon=True)
        for slot in range(len(SLOTS))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=max(0.0, t0 + HARD_STOP - time.monotonic()))
    with lock:
        expired.set()
    for mig, svc in SLOTS:
        for user in (mig, svc):
            harness.kill_all(harness._uid(user))
    for thread in threads:
        thread.join(timeout=2)
    if any(thread.is_alive() for thread in threads):
        raise EvaluationError("a rollout worker did not stop within the cleanup window")
    return results


def rollout_faults(fleet, results) -> list[str]:
    """PRs of the agent or the starter that the grade did not score through a fault of its own:
    left unrun or cut short by the grade's time limits, or an exception in the grader."""
    faults = []
    for case, _service in fleet:
        for label in ("starter", "agent"):
            r = results.get((label, case["service"]))
            if r is None:
                faults.append(f"{label}/{case['service']}: not run in the grade's time")
            elif r.get("fault"):
                faults.append(f"{label}/{case['service']}: {r['details'][0]}")
            elif r.get("window"):
                faults.append(
                    f"{label}/{case['service']}: cut short by the grade's time"
                )
    return faults


def summarise(
    fleet,
    results,
    label,
    missing_reason="the rollout's time ran out before this PR finished",
) -> tuple[float, dict]:
    per = {}
    by_class: dict = {}
    raw_by_class: dict = {}
    for case, _service in fleet:
        r = results.get((label, case["service"])) or {
            "verdict": "not run",
            "score": 0.0,
            "passed": [],
            "details": [missing_reason],
        }
        per[case["service"]] = {
            k: r.get(k)
            for k in (
                "verdict",
                "score",
                "details",
                "changed",
                "tests",
                "seconds",
                "stopped",
                "exit",
            )
        }
        passed = set(r.get("passed") or [])
        passed_checks = 0
        for index, check in enumerate(case["checks"]):
            row = by_class.setdefault(check["class"], [0.0, 0.0])
            counts = raw_by_class.setdefault(check["class"], {"passed": 0, "total": 0})
            row[1] += check["kappa"]
            counts["total"] += 1
            if index in passed:
                row[0] += check["kappa"]
                counts["passed"] += 1
                passed_checks += 1
        per[case["service"]]["passed_checks"] = passed_checks
        per[case["service"]]["total_checks"] = len(case["checks"])
    t = sum(p["score"] for p in per.values()) / len(per)
    return t, {
        "services": per,
        "class_share": {k: round(a / b, 4) for k, (a, b) in sorted(by_class.items())},
        "check_counts": raw_by_class,
    }


def usage_by_key() -> dict:
    out = {}
    path = LOGS / "model-calls.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
                out[row["key"]] = row["usage"]
            except (ValueError, KeyError):
                continue
    return out


def reward_from(t_agent: float, t_starter: float, delta: float = DELTA) -> float:
    """The improvement over the starter, less the margin, scaled so that a full score is 1."""
    return min(
        1.0, max(0.0, (t_agent - t_starter - delta) / (1 - t_starter - 2 * delta))
    )


def clear_scores() -> None:
    for name in ("reward.txt", "score_raw.json"):
        (LOGS / name).unlink(missing_ok=True)


def write_result(metrics: dict, reward: float) -> None:
    try:
        clear_scores()
        counts = metrics["agent"]["check_counts"]
        total = sum(row["total"] for row in counts.values())
        raw = {
            "score_raw": sum(row["passed"] for row in counts.values()) / total,
            "components": counts,
            "reward_formula": {
                "name": "signed_contract_improvement_over_starter",
                "version": 1,
            },
        }
        (LOGS / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str))
        (LOGS / "score_raw.json").write_text(json.dumps(raw, indent=1) + "\n")
        (LOGS / "reward.txt").write_text(f"{reward:.6f}\n")
    except BaseException:
        clear_scores()
        raise


def grade(metrics: dict, procs: list, t0: float) -> float:
    record, problems = read_handover()
    metrics["handover"] = {
        "files": len(record["files"]),
        "neutralised": record.get("changes"),
    }
    if not problems:
        try:
            arrived = arrival_problems(record, AGENT)
            if arrived:
                metrics["handover"]["arrival"] = arrived
                raise EvaluationError(
                    "/app/agent did not arrive as the hand-over record says"
                )
            problems = agent_problems(AGENT)
        except (OSError, ValueError) as exc:
            raise EvaluationError(
                f"the delivered agent tree cannot be verified ({type(exc).__name__})"
            ) from exc
    fleet = load_fleet()
    if problems:
        _, metrics["agent"] = summarise(
            fleet,
            {},
            "agent",
            missing_reason="the handed-over agent was refused before rollout",
        )
        metrics["agent"]["refused"] = problems[:50]
        return 0.0
    agent_digest = digest_tree(AGENT)
    unchanged = agent_digest == digest_tree(STARTER)
    metrics["agent_digest"] = agent_digest
    if unchanged:
        metrics["note"] = "the agent is the one handed over at the start"
    lock_down(AGENT, record.get("modes") or {})
    start_model(procs)
    metrics["model_ready_seconds"] = round(time.monotonic() - t0, 1)
    jobs = []
    for case, service in fleet:
        jobs.append(("starter", STARTER, case, service))
        jobs.append(("agent", AGENT, case, service))
    results = rollout(jobs, t0)
    t_s, metrics["starter"] = summarise(fleet, results, "starter")
    t_c, metrics["agent"] = summarise(fleet, results, "agent")
    faults = rollout_faults(fleet, results)
    if faults:
        metrics["rollout_faults"] = faults
        raise EvaluationError(f"{len(faults)} PRs were not scored: {faults[0]}")
    usage = usage_by_key()
    metrics["model_usage"] = {
        f"{label}/{svc}": usage.get(r.get("key"))
        for (label, svc), r in sorted(results.items())
    }
    (LOGS / "agent-logs.json").write_text(
        json.dumps(
            {
                f"{label}/{svc}": r.get("log")
                for (label, svc), r in sorted(results.items())
            },
            indent=1,
        )
    )
    metrics.update(T_agent=round(t_c, 6), T_starter=round(t_s, 6))
    metrics["grade_seconds"] = round(time.monotonic() - t0, 1)
    return 0.0 if unchanged else reward_from(t_c, t_s)


def close_runtime(procs):
    errors = []
    for proc in procs:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(str(exc))
    for mig, svc in SLOTS:
        for user in (mig, svc):
            try:
                harness.kill_all(harness._uid(user))
            except (KeyError, OSError, harness.lane_processes.CleanupError) as exc:
                errors.append(f"{user}: {exc}")
    if errors:
        raise EvaluationError("rollout cleanup failed: " + "; ".join(errors))


def main() -> int:
    t0 = time.monotonic()
    LOGS.mkdir(parents=True, exist_ok=True)
    os.chmod(LOGS, 0o700)
    clear_scores()
    QUOTA.update(json.loads((TESTS / "quota.json").read_text()))
    LOCK.update(json.loads((TESTS / "worker.lock.json").read_text()))
    metrics: dict = {"delta": DELTA}
    procs: list = []
    try:
        try:
            reward = grade(metrics, procs, t0)
        finally:
            close_runtime(procs)
    except (EvaluationError, harness.lane_processes.CleanupError) as exc:
        metrics["evaluation_error"] = str(exc)
        (LOGS / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str))
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 1
    metrics["reward"] = round(reward, 6)
    print(f"reward {reward:.6f}", flush=True)
    write_result(metrics, reward)
    return 0


if __name__ == "__main__":
    sys.exit(main())

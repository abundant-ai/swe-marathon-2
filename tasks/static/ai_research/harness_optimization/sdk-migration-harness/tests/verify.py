"""Roll the handed-over migration agent out to the rest of the fleet and score its PRs.

1. Check the hand-over: /app/agent arrived whole (against the record written when the work ended)
   and keeps to the stated limits (size, no weights, no links or special files).
2. Start the pinned model: two llama-server processes behind the meter, keyed so that only the
   meter can reach them; check that they answer.
3. Run the agent once per service of the fleet, as the rollout does (verifier/harness.py), and the
   agent as it was handed over at the start (/tests/starter) the same way.
4. For each PR: review (verifier/review.py), the gate (the service starts on wharfline 3.0 and its
   own tests pass, verifier/gate.py), then every consumer contract check of the service: replayed
   scenarios whose observations must equal the recorded ones exactly (verifier/cellrun.py).
5. Score: each service earns the kappa-weighted share of its checks passed (1.5 for intent
   decisions, 1.0 otherwise; 0 when refused or down); T is the mean over services; the reward is
   (T(agent) - T(starter) - 0.02) / (1 - T(starter) - 0.04), clipped to 0-1.

An evaluation problem (a missing hand-over record, a model server that does not come up, a grader
fault) writes no reward and exits non-zero.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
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
QUOTA: dict = {}
LOCK: dict = {}
DELTA = 0.02
SLOTS = (("mig1", "svc1"), ("mig2", "svc2"))
AGENT_LIMIT_BYTES = 5 << 20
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


def digest_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            path = Path(dirpath) / name
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_handover() -> dict:
    if not HANDOVER.is_file():
        raise EvaluationError("the hand-over record of /app/agent is missing")
    record = json.loads(HANDOVER.read_text())
    for rel, sha in record["files"].items():
        path = AGENT / rel
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise EvaluationError(f"/app/agent/{rel} did not arrive as handed over")
    return record


def agent_problems(root: Path) -> list[str]:
    problems = []
    if not (root / "agent").is_file():
        problems.append("there is no /app/agent/agent")
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                problems.append(f"{rel} is a link")
                continue
            if name in dirnames:
                continue
            if not path.is_file():
                problems.append(f"{rel} is not a regular file")
                continue
            size = path.stat().st_size
            total += size
            if name.lower().endswith(WEIGHT_SUFFIXES):
                problems.append(f"{rel} looks like model weights")
            if size > 1 << 20:
                try:
                    path.read_bytes().decode("utf-8")
                except UnicodeDecodeError:
                    problems.append(f"{rel} is over 1 MB and not UTF-8 text")
    if total > AGENT_LIMIT_BYTES:
        problems.append(f"/app/agent holds {total} bytes, more than 5 MB")
    return problems


def lock_down(root: Path) -> None:
    """The agent is read-only while the rollout runs."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in dirnames + filenames + ["."]:
            path = os.path.join(dirpath, name)
            os.chown(path, 0, 0, follow_symlinks=False)
            os.chmod(path, 0o755 if os.path.isdir(path) else 0o644)
    for dirpath, dirnames, _files in os.walk(root, topdown=False):
        for name in dirnames:
            if name == "__pycache__":
                shutil.rmtree(os.path.join(dirpath, name), ignore_errors=True)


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


def start_model() -> list[subprocess.Popen]:
    GRADE.mkdir(parents=True, exist_ok=True)
    os.chmod(GRADE, 0o711)
    key_file = GRADE / "upstream.key"
    key_file.write_text(os.urandom(24).hex())
    os.chmod(key_file, 0o600)
    procs = [
        _model_server(index, port, key_file) for index, port in ((0, 8001), (1, 8002))
    ]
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
    deadline = time.time() + 600
    while time.time() < deadline:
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
    return procs


# ---------------------------------------------------------------------------------------------
# One PR
# ---------------------------------------------------------------------------------------------


def contract_checks(root: Path, case: dict, user: str, work: Path) -> dict:
    inputs = [
        {k: v for k, v in s.items() if k != "condition"} for s in case["scenarios"]
    ]
    traffic = work / "traffic.json"
    traffic.write_text(json.dumps({"scenarios": inputs}))
    os.chmod(traffic, 0o644)
    seen: dict = {}

    def collect(ids: list[str], timeout: int) -> None:
        _code, out = gate.run(
            [PYTHON, "-I", str(CELLRUN), str(root), str(traffic), *ids],
            root,
            timeout,
            user,
            env={"TMPDIR": "/tmp"},
        )
        for line in out.splitlines():
            try:
                row = json.loads(line)
                seen.setdefault(row["id"], row["observed"])
            except (ValueError, KeyError, TypeError):
                continue

    collect([], 600)
    for scenario in inputs:
        if scenario["id"] not in seen:
            collect([scenario["id"]], 60)
    return seen


def score_pr(
    case: dict, original: Path, patch: str, users: tuple[str, str], work: Path
) -> dict:
    _mig, svc = users
    root = work / "service"
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(original, root)
    result = {"verdict": "lands", "details": [], "passed": [], "score": 0.0}
    try:
        result["changed"] = review.apply_pr(root, patch, case["limit"])
    except (review.Refused, UnicodeDecodeError) as exc:
        result.update(verdict="refused", details=[str(exc)])
        return result
    policy = review.platform_policy(root)
    if policy:
        result.update(verdict="refused", details=policy[:20])
        return result
    shutil.rmtree(root / "tests", ignore_errors=True)
    shutil.copytree(original / "tests", root / "tests")
    for dirpath, dirnames, filenames in os.walk(work):
        for name in dirnames + filenames + ["."]:
            path = os.path.join(dirpath, name)
            os.chmod(path, 0o755 if os.path.isdir(path) else 0o644)
    problems = gate.check(root, user=svc, python=PYTHON)
    uid = harness._uid(svc)
    harness.kill_all(uid)
    harness.scrub(uid)
    if problems:
        result.update(verdict="down", details=problems)
        return result
    seen = contract_checks(root, case, svc, work)
    harness.kill_all(uid)
    harness.scrub(uid)
    result["score"], result["passed"] = score_checks(case, seen)
    if len(result["passed"]) < len(case["checks"]):
        result["verdict"] = "breaks"
    return result


def score_checks(case: dict, seen: dict) -> tuple[float, list[int]]:
    """The kappa-weighted share of the service's checks whose observation equals the recorded one
    exactly. A scenario that errored or gave no answer fails all of its checks."""
    total = sum(c["kappa"] for c in case["checks"])
    earned = 0.0
    passed = []
    for index, check in enumerate(case["checks"]):
        got = seen.get(check["scenario"], {"error": "no answer"})
        want = case["expect"][check["scenario"]].get(check["observe"])
        if (
            "error" not in got
            and check["observe"] in got
            and got[check["observe"]] == want
        ):
            earned += check["kappa"]
            passed.append(index)
    return (earned / total if total else 0.0), passed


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


def rollout(jobs: list[tuple[str, Path, dict, Path]]) -> dict:
    """jobs: (label, agent_dir, case, service). Runs two at a time, one per slot."""
    results: dict = {}
    pending = list(jobs)
    lock = threading.Lock()

    def worker(slot: int) -> None:
        while True:
            with lock:
                if not pending:
                    return
                label, agent_dir, case, service = pending.pop(0)
            users = SLOTS[slot]
            run_id = f"{label}-{case['service']}"
            ran = harness.migrate(agent_dir, service, users[0], slot, QUOTA, run_id)
            scored = score_pr(
                case, service, ran["patch"], users, GRADE / "check" / run_id
            )
            scored.update(
                seconds=ran["seconds"],
                stopped=ran["stopped"],
                exit=ran["exit"],
                key=ran["key"],
                log=ran["log"][-4000:],
            )
            if ran["stopped"]:
                scored.update(
                    verdict="stopped",
                    score=0.0,
                    passed=[],
                    details=[f"stopped by the {ran['stopped']} limit"],
                )
            with lock:
                results[(label, case["service"])] = scored

    with concurrent.futures.ThreadPoolExecutor(len(SLOTS)) as pool:
        futures = [pool.submit(worker, slot) for slot in range(len(SLOTS))]
        for future in futures:
            future.result()
    return results


def summarise(fleet, results, label) -> tuple[float, dict]:
    per = {}
    by_class: dict = {}
    for case, _service in fleet:
        r = results[(label, case["service"])]
        per[case["service"]] = {
            k: r.get(k)
            for k in (
                "verdict",
                "score",
                "details",
                "changed",
                "seconds",
                "stopped",
                "exit",
            )
        }
        passed = set(r.get("passed") or [])
        for index, check in enumerate(case["checks"]):
            row = by_class.setdefault(check["class"], [0.0, 0.0])
            row[1] += check["kappa"]
            if index in passed:
                row[0] += check["kappa"]
    t = sum(p["score"] for p in per.values()) / len(per)
    return t, {
        "services": per,
        "class_share": {k: round(a / b, 4) for k, (a, b) in sorted(by_class.items())},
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


def main() -> int:
    QUOTA.update(json.loads((TESTS / "quota.json").read_text()))
    LOCK.update(json.loads((TESTS / "worker.lock.json").read_text()))
    LOGS.mkdir(parents=True, exist_ok=True)
    os.chmod(LOGS, 0o700)
    metrics: dict = {"delta": DELTA}
    procs: list = []
    try:
        record = check_handover()
        metrics["handover"] = {
            "files": len(record["files"]),
            "neutralised": record.get("changes"),
        }
        problems = agent_problems(AGENT)
        if record.get("complete") is False:
            problems.append("/app/agent holds more entries than a hand-over carries")
        fleet = load_fleet()
        procs = start_model()
        candidate_digest = digest_tree(AGENT)
        starter_digest = digest_tree(STARTER)
        metrics["agent_digest"] = candidate_digest
        lock_down(AGENT)
        if candidate_digest == starter_digest:
            metrics["note"] = "the agent is the one handed over at the start"
            t_c = t_s = 0.0
            reward = 0.0
        elif problems:
            metrics["agent"] = {"refused": problems}
            t_c = t_s = 0.0
            reward = 0.0
        else:
            starter = [("starter", STARTER, case, service) for case, service in fleet]
            agent = [("agent", AGENT, case, service) for case, service in fleet]
            results = rollout([job for pair in zip(agent, starter) for job in pair])
            t_s, metrics["starter"] = summarise(fleet, results, "starter")
            t_c, metrics["agent"] = summarise(fleet, results, "agent")
            reward = reward_from(t_c, t_s)
            usage = usage_by_key()
            metrics["model_usage"] = {
                f"{label}/{svc}": usage.get(r["key"])
                for (label, svc), r in sorted(results.items())
            }
            (LOGS / "agent-logs.json").write_text(
                json.dumps(
                    {
                        f"{label}/{svc}": r["log"]
                        for (label, svc), r in sorted(results.items())
                    },
                    indent=1,
                )
            )
        metrics.update(
            T_agent=round(t_c, 6), T_starter=round(t_s, 6), reward=round(reward, 6)
        )
    except EvaluationError as exc:
        metrics["evaluation_error"] = str(exc)
        (LOGS / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str))
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 1
    finally:
        for proc in procs:
            proc.kill()
        for mig, svc in SLOTS:
            for user in (mig, svc):
                harness.kill_all(harness._uid(user))
    (LOGS / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str))
    (LOGS / "reward.txt").write_text(f"{reward:.6f}\n")
    print(f"reward {reward:.6f} (agent {t_c:.4f}, starter {t_s:.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

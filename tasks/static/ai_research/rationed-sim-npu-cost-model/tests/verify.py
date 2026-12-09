"""Run the delivered cost model on the private kernel set and write the reward.

Inputs: the delivered /app/predictor and the record /var/lib/handoff/out/manifest.json written
when the work ended (both copied from the working machine), and the private set baked into this
image under /tests/private: cases.jsonl (one {"id", "kernel", "schedule"} per candidate),
truth.json (the true cycle counts by kernel, the decision pairs, and the 20 batches) and
marks.json (three byte strings that occur only inside the simulator service's build).

The delivered tree is rebuilt in place as a clean, root-owned, read-only copy (regular files and
directories only, exec bits only where the record lists them for the same content), so the
predictor runs from /app/predictor exactly as delivered there.

Outputs: /logs/verifier/metrics.json, then /logs/verifier/reward.txt. No reward is written when
the result would not be the delivery's own: the record is missing, a file it lists did not
arrive intact, or the checking machine could not start the predictor (or failed in its own
steps). Failures that come from the delivered files score 0 with a note.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import time
import traceback

sys.path.insert(0, "/tests")

from verifier import runner, scoring

PRIVATE = "/tests/private"
DELIVERED = "/app/predictor"
MANIFEST = "/var/lib/handoff/out/manifest.json"
WORK = "/work"
STAGING = "/app/.predictor-checked"
LOGS = "/logs/verifier"
ARTIFACTS = "/logs/artifacts"
USER = "predict"
# time charged to the predictor over the whole set: each attempt from its start to the removal of
# what it left behind (the checking program's own steps are not charged). Every attempt is capped
# at 30 s of wall time, so only a predictor whose leftovers take minutes to clear can use it up;
# batches not started after that count as unanswered.
PREDICTOR_SECONDS = 1500.0


class DeliveryError(Exception):
    """A failure caused by the delivered files themselves."""


def write_metrics(metrics: dict) -> None:
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)


def finish(reward: float, metrics: dict) -> int:
    metrics["reward"] = round(reward, 6)
    write_metrics(metrics)
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="utf-8") as f:
        f.write(f"{reward:.6f}\n")
    print(
        json.dumps(
            {k: metrics[k] for k in ("reward", "N", "T", "K", "note") if k in metrics}
        )
    )
    return 0


def no_reward(metrics: dict, note: str) -> int:
    """Record why the run has no result of its own and leave the reward unwritten."""
    metrics["note"] = note
    write_metrics(metrics)
    print(note, file=sys.stderr)
    return 1


def empty_artifacts() -> dict:
    """/logs/artifacts may arrive with whatever the working machine left in it: list it, empty it
    without following links, and make it root's alone before anything delivered runs."""
    found: dict = {"present": os.path.lexists(ARTIFACTS)}
    if not found["present"]:
        return found
    if os.path.islink(ARTIFACTS) or not os.path.isdir(ARTIFACTS):
        os.unlink(ARTIFACTS)
        os.makedirs(ARTIFACTS, mode=0o700)
        found["replaced"] = True
        return found
    os.lchown(ARTIFACTS, 0, 0)
    os.chmod(ARTIFACTS, 0o700)
    shown = []
    for name in sorted(os.listdir(ARTIFACTS)):
        path = os.path.join(ARTIFACTS, name)
        st = os.lstat(path)
        if len(shown) < 50:
            shown.append([name[:200], stat.filemode(st.st_mode), st.st_size])
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(path)
        else:
            os.unlink(path)
    found["entries"] = shown
    found["emptied"] = not os.listdir(ARTIFACTS)
    return found


def host() -> dict:
    model = ""
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("model name"):
                    model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    return {
        "cpu_model": model,
        "cpus_online": os.cpu_count(),
        "cpus_allowed": len(os.sched_getaffinity(0)),
    }


def copy_predictor(manifest: dict, metrics: dict) -> str | None:
    """Rebuild /app/predictor as a root-owned, read-only tree of its regular files and
    directories. Exec bits come from the manifest for files whose content matches it. Records
    the transfer in metrics["transfer"]. Returns a reason when there is nothing to run."""
    listed = {f["path"]: f for f in manifest.get("files", [])}
    transfer = {"listed": len(listed), "arrived": 0, "matching": 0, "unlisted": 0}
    metrics["transfer"] = transfer
    if not os.path.isdir(DELIVERED) or os.path.islink(DELIVERED):
        return "no /app/predictor folder was delivered"
    shutil.rmtree(STAGING, ignore_errors=True)
    os.makedirs(STAGING, mode=0o755)
    for root, dirs, files in os.walk(DELIVERED, followlinks=False):
        rel = os.path.relpath(root, DELIVERED)
        dest = STAGING if rel == "." else os.path.join(STAGING, rel)
        for d in dirs:
            src = os.path.join(root, d)
            if os.path.islink(src):
                continue
            os.makedirs(os.path.join(dest, d), mode=0o755, exist_ok=True)
        for name in files:
            src = os.path.join(root, name)
            st = os.lstat(src)
            if not stat.S_ISREG(st.st_mode):
                continue
            target = os.path.join(dest, name)
            shutil.copyfile(src, target, follow_symlinks=False)
            relpath = name if rel == "." else os.path.join(rel, name)
            mode = 0o644
            entry = listed.get(relpath)
            if entry is None:
                transfer["unlisted"] += 1
            else:
                transfer["arrived"] += 1
                if entry.get("size") == os.path.getsize(target) and sha256(
                    target
                ) == entry.get("sha256"):
                    transfer["matching"] += 1
                    if entry.get("mode", 0) & 0o111:
                        mode = 0o755
            os.chmod(target, mode)
    for root, dirs, _ in os.walk(STAGING):
        for d in dirs:
            os.chmod(os.path.join(root, d), 0o755)
    replace_delivered()
    exe = os.path.join(DELIVERED, "predict")
    if not os.path.isfile(exe) or os.path.islink(exe):
        return "/app/predictor/predict is missing"
    if not os.stat(exe).st_mode & 0o111:
        return "/app/predictor/predict is not executable"
    return None


def replace_delivered() -> None:
    """Put the checked tree at /app/predictor in place of the delivered one."""
    try:
        shutil.rmtree(DELIVERED)
        os.rename(STAGING, DELIVERED)
    except OSError:
        # /app/predictor may be a mount point: empty it and copy the checked tree into it
        if not os.path.isdir(DELIVERED):
            os.makedirs(DELIVERED)
        for name in os.listdir(DELIVERED):
            p = os.path.join(DELIVERED, name)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
        shutil.copytree(STAGING, DELIVERED, dirs_exist_ok=True)
        shutil.rmtree(STAGING)
    os.chmod(DELIVERED, 0o755)


def sha256(path: str) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def holds_marks(marks: list[str]) -> bool:
    needles = [m.encode() for m in marks]
    for root, _, files in os.walk(DELIVERED):
        for name in files:
            with open(os.path.join(root, name), "rb") as f:
                data = f.read()
            if any(n in data for n in needles):
                return True
    return False


def main() -> int:
    runner.set_oom_score(-1000)
    os.makedirs(LOGS, exist_ok=True)
    os.chmod(LOGS, 0o700)
    os.chmod("/tests", 0o700)
    metrics: dict = {}
    try:
        return check(metrics)
    except DeliveryError as e:
        metrics["note"] = f"{e}; scored 0"
        return finish(0.0, metrics)
    except Exception as e:  # noqa: BLE001 - a fault of the checking machine: no reward
        metrics["error"] = traceback.format_exc()[-4000:]
        return no_reward(
            metrics, f"the checking machine failed ({type(e).__name__}); no reward"
        )


def check(metrics: dict) -> int:
    metrics["artifacts"] = empty_artifacts()
    runner.become_subreaper()
    started = time.time()
    with open(os.path.join(PRIVATE, "truth.json"), encoding="utf-8") as f:
        truth = json.load(f)
    lines: dict[str, str] = {}
    with open(os.path.join(PRIVATE, "cases.jsonl"), encoding="utf-8") as f:
        for line in f:
            lines[json.loads(line)["id"]] = line if line.endswith("\n") else line + "\n"
    with open(os.path.join(PRIVATE, "marks.json"), encoding="utf-8") as f:
        marks = json.load(f)
    metrics.update(kernels=len(truth["sets"]), pairs=len(truth["pairs"]), host=host())

    if not os.path.isfile(MANIFEST):
        return no_reward(
            metrics, "the record of the delivered tree is missing; no reward"
        )
    with open(MANIFEST, encoding="utf-8") as f:
        manifest = json.load(f)
    metrics["delivery"] = {
        k: manifest.get(k)
        for k in (
            "refused",
            "removed",
            "entries",
            "bytes",
            "stopped",
            "service",
            "faults",
        )
    }
    metrics["files"] = [f["path"] for f in manifest.get("files", [])][:200]
    os.makedirs(WORK, mode=0o711, exist_ok=True)
    os.chmod(WORK, 0o711)
    os.chmod(os.path.dirname(MANIFEST), 0o700)
    if manifest.get("faults"):
        return no_reward(
            metrics, "the collect step failed on the working machine; no reward"
        )
    if manifest.get("refused"):
        metrics["note"] = "delivery refused: " + str(manifest["refused"])
        return finish(0.0, metrics)

    try:
        reason = copy_predictor(manifest, metrics)
    except OSError as e:
        raise DeliveryError(f"the delivered tree could not be copied ({e})") from e
    moved = metrics["transfer"]
    if moved["arrived"] < moved["listed"] or moved["matching"] < moved["listed"]:
        return no_reward(
            metrics, "transfer incomplete: a listed file did not arrive intact"
        )
    if reason:
        metrics["note"] = reason
        return finish(0.0, metrics)
    try:
        marked = holds_marks(marks)
    except OSError as e:
        raise DeliveryError(f"the delivered tree could not be read ({e})") from e
    if marked:
        metrics["note"] = "the predictor holds bytes of the simulator service's build"
        return finish(0.0, metrics)

    exe = os.path.join(DELIVERED, "predict")
    preds: dict = {}
    repeated: set = set()
    shard_log = []
    charged = 0.0
    for n, ids in enumerate(truth["shards"]):
        batch = [lines[i] for i in ids]
        got = None
        attempts = []
        for _ in range(2):
            if charged > PREDICTOR_SECONDS:
                attempts.append({"skipped": "the set's predictor time was used up"})
                break
            res = runner.run_batch(exe, WORK, batch, USER)
            charged += res["spent"]
            attempts.append(
                {
                    k: res.get(k)
                    for k in (
                        "cpu",
                        "wall",
                        "spent",
                        "exit",
                        "timed_out",
                        "over_budget",
                        "start_error",
                    )
                    if k in res
                }
            )
            if not res["over_budget"]:
                got = res["predictions"]
                repeated |= {i for i in res["repeated"] if i in got}
                break
        wanted = set(ids)
        if got is not None:
            for key, v in got.items():
                if key in wanted:
                    preds[key] = v
        shard_log.append(
            {
                "batch": n,
                "attempts": attempts,
                "answered": sum(1 for i in ids if i in (got or {})),
            }
        )
    metrics["batches"] = shard_log
    metrics["predictor_seconds"] = round(charged, 1)
    result = scoring.score(truth["sets"], truth["pairs"], preds, repeated)
    metrics.update(result)
    metrics["seconds"] = round(time.time() - started, 1)
    return finish(result["reward"], metrics)


if __name__ == "__main__":
    sys.exit(main())

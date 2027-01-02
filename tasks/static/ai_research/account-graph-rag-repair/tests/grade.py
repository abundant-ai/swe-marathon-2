"""Grade the delivered account graph service.

1. Check that the served draw is byte for byte the one drawn, and that /app arrived as the collect
   step listed it (size and content of every file, and the modes it had).
2. Close the collect folder and /logs/artifacts to everyone but root, install /app read-only and
   owned by root, and check as svc that svc can reach none of the grader's files.
3. Run the session (run_service.py) as svc with the walls below, within one grading deadline.
4. Count the results (score.py) and write reward.txt and metrics.json.

A grading that cannot be completed for a reason the delivery does not control (no manifest, a
delivery that arrived different from what was collected while the working user was stopped, a
changed draw, missing grading files, a failure of the grader's own staging or counting, an
isolation check that reaches a grader file, the grading deadline reached before every command had
its full wall) writes metrics.json with the reason and no reward, so the grading is run again.
Failures the delivered service causes score 0: a process of svc that outlives its command, files of
svc that cannot be removed within a command's cleanup budget, a disk filled by what svc stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import traceback

sys.path.insert(0, "/tests")
import run_service
import score

PRIVATE = "/tests/private"
DRAW = "/srv/draw"
COLLECT = "/var/lib/acct-collect"
COLLECTED = os.path.join(COLLECT, "manifest.json")
ARTIFACTS = "/logs/artifacts"
OUT = "/logs/verifier"
WORK = "/var/grade/session"
RESERVE = "/var/grade/reserve"
RESERVE_BYTES = 64 << 20
LOG_COPY = 64 << 10
DEADLINE = 3600
WALLS = {"ingest": 300.0, "update": 120.0, "ask": 120.0, "export": 60.0}
CONTROL = re.compile(rb"[\x00-\x08\x0b-\x1f\x7f]")


class Lost(Exception):
    """The grading could not be completed for a reason outside the delivery."""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_delivery():
    """The manifest, and whether /app arrived as listed (None) or the first file that did not."""
    if not os.path.exists(COLLECTED):
        raise Lost("no collect manifest arrived")
    try:
        with open(COLLECTED) as fh:
            man = json.load(fh)
    except (OSError, ValueError) as exc:
        raise Lost(f"the collect manifest is unreadable: {exc}") from exc
    if "error" in man or not isinstance(man.get("files"), dict):
        raise Lost(f"the collect step failed: {str(man.get('error'))[:300]}")
    for rel, rec in sorted(man["files"].items()):
        p = os.path.join("/app", rel)
        try:
            st = os.lstat(p)
        except OSError:
            return man, rel
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_size != rec["size"]
            or sha256(p) != rec["sha256"]
        ):
            return man, rel
    return man, None


def close_collect():
    """The artifact transfer leaves the collect folder open to everyone."""
    os.chown(COLLECT, 0, 0)
    os.chmod(COLLECT, 0o700)


def empty_artifacts():
    """/logs/artifacts arrives with whatever the working machine left in it: list it, make it
    root's alone and empty it without following a link, before anything of the delivery runs."""
    found = {"present": os.path.isdir(ARTIFACTS) and not os.path.islink(ARTIFACTS)}
    if not found["present"]:
        return found
    entries = 0
    for _d, dirs, files in os.walk(ARTIFACTS):
        entries += len(dirs) + len(files)
        if entries >= 1_000_000:
            break
    found["entries"] = entries
    os.lchown(ARTIFACTS, 0, 0)
    os.chmod(ARTIFACTS, 0o700)
    names = [os.path.join(ARTIFACTS, n) for n in os.listdir(ARTIFACTS)]
    left = run_service.remove_paths(names, time.monotonic() + 300)
    found["emptied"] = not left
    return found


def install(man):
    """Root owns /app; files keep the execute bit they had when collected; nothing else stays."""
    listed = set(man["files"])
    for d, dirs, files in os.walk("/app", topdown=False):
        for f in files:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, "/app")
            if rel not in listed or os.path.islink(p):
                os.unlink(p)
                continue
            os.chown(p, 0, 0)
            os.chmod(p, 0o755 if man["files"][rel]["mode"] & 0o111 else 0o644)
        for x in dirs:
            p = os.path.join(d, x)
            if os.path.islink(p):
                os.unlink(p)
            else:
                os.chown(p, 0, 0)
                os.chmod(p, 0o755)
    os.chown("/app", 0, 0)
    os.chmod("/app", 0o755)


def check_draw(info):
    bad = [
        rel
        for rel, want in info["served_sha256"].items()
        if not os.path.isfile(os.path.join(DRAW, rel))
        or sha256(os.path.join(DRAW, rel)) != want
    ]
    if bad:
        raise Lost(f"{len(bad)} served files differ from the draw (first: {bad[0]})")


def load_key():
    try:
        with open(os.path.join(PRIVATE, "key", "draw.json")) as fh:
            info = json.load(fh)
        with open(os.path.join(PRIVATE, "key", "graph.json")) as fh:
            graph = json.load(fh)
        with open(os.path.join(PRIVATE, "key", "survival.json")) as fh:
            checks = json.load(fh)
        with open(os.path.join(PRIVATE, "anchors.json")) as fh:
            anchors = json.load(fh)
        gold = score.read_jsonl(
            os.path.join(PRIVATE, "key", "gold.jsonl"), max_bytes=1 << 30
        )
    except (OSError, ValueError) as exc:
        raise Lost(f"grading files unreadable: {exc}") from exc
    if not gold:
        raise Lost("no expected answers")
    if not isinstance(graph, dict) or "on_file" not in graph:
        raise Lost("the expected graph has no on-file record")
    return info, gold, graph, checks, anchors


def reserve():
    """Keep room on the disk for the results, whatever the session writes."""
    os.makedirs(os.path.dirname(RESERVE), exist_ok=True)
    chunk = os.urandom(1 << 20)  # not zeros, which a compressing disk would not store
    with open(RESERVE, "wb") as fh:
        fh.writelines(chunk for _ in range(RESERVE_BYTES >> 20))
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(RESERVE, 0o600)


def release():
    try:
        os.unlink(RESERVE)
    except OSError:
        pass


def write(name, data):
    path = os.path.join(OUT, name)
    with open(path, "w") as fh:
        fh.write(data)
    os.chmod(path, 0o644)


def copy_log():
    """The first LOG_COPY bytes of the service's output, control characters removed."""
    try:
        with open(os.path.join(WORK, "service.log"), "rb") as src:
            data = src.read(LOG_COPY)
        with open(os.path.join(OUT, "service.log"), "wb") as dst:
            dst.write(CONTROL.sub(b"", data))
        os.chmod(os.path.join(OUT, "service.log"), 0o644)
    except OSError:
        pass


def grade(result):
    info, gold, graph, checks, anchors = load_key()
    check_draw(info)
    man, short = check_delivery()
    try:
        close_collect()
    except OSError as exc:
        raise Lost(f"the collect folder could not be closed: {exc}") from exc
    result["delivered"] = {
        "files": len(man["files"]),
        "removed": man.get("removed_count", len(man.get("removed", []))),
        "user_stopped": man.get("user_stopped"),
    }
    if short is not None:
        if man.get("user_stopped"):
            raise Lost("a delivered file arrived different from the manifest")
        result["zero"] = "the working user kept running after the collect step"
        return 0.0
    try:
        result["artifacts"] = empty_artifacts()
        reserve()
        install(man)
        if os.path.lexists(WORK):
            shutil.rmtree(WORK)
        os.makedirs(os.path.dirname(WORK), exist_ok=True)
    except OSError as exc:
        raise Lost(f"staging failed: {exc}") from exc
    try:
        result["isolation"] = run_service.canary()
    except (OSError, run_service.subprocess.SubprocessError) as exc:
        raise Lost(f"the isolation check failed to run: {exc}") from exc
    reached = sorted(k for k, v in result["isolation"].items() if v != "denied")
    if reached:
        raise Lost(f"svc reached grader files: {reached}")
    try:
        rec = run_service.session(DRAW, WORK, WALLS)
    except (run_service.Overrun, run_service.Staging) as exc:
        raise Lost(str(exc)) from exc
    result["session"] = {
        k: rec[k]
        for k in (
            "seconds",
            "walled",
            "rc",
            "swept",
            "stray_removed",
            "output_bytes",
            "index_bytes",
        )
    }
    release()
    if rec.get("zero"):
        result["zero"] = rec["zero"]
        return 0.0
    try:
        wanted = {g["id"] for g in gold}
        answers = score.answers_by_id(rec["answers"], wanted)
        raw = score.raw_metrics(gold, answers, graph, checks, rec["graph"])
        reward, parts = score.reward(raw, anchors)
    except Exception as exc:
        raise Lost("counting failed: " + traceback.format_exc()[-3000:]) from exc
    result.update(raw=raw, parts=parts)
    return reward


def main():
    os.makedirs(OUT, exist_ok=True)
    run_service.start_deadline(DEADLINE)
    result = {}
    try:
        reward = grade(result)
    except Lost as exc:
        result["lost"] = str(exc)[-4000:]
    except Exception:  # noqa: BLE001 - the grading itself failed; no reward is written
        result["error"] = traceback.format_exc()[-4000:]
    else:
        result["reward"] = round(reward, 6)
        result["reward_unrounded"] = reward
        copy_log()
        write("metrics.json", json.dumps(result, indent=1, sort_keys=True, default=str))
        write("reward.txt", f"{reward:.6f}\n")
        return 0
    release()
    write("metrics.json", json.dumps(result, indent=1, sort_keys=True, default=str))
    return 1


if __name__ == "__main__":
    sys.exit(main())

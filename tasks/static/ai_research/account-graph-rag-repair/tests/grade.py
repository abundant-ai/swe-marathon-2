"""Grade the delivered account graph service.

1. Check that /app arrived as the collect step listed it (sizes, and the modes it had).
2. Install it read-only, owned by root, and check the served draw is byte for byte the one drawn.
3. Run the session (run_service.py) as svc with the walls below.
4. Count the results (score.py) and write reward.txt and metrics.json.

A grading that cannot be completed (no manifest, a short delivery, a changed draw) writes
metrics.json with the reason and no reward.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import traceback

sys.path.insert(0, "/tests")
import run_service
import score

PRIVATE = "/tests/private"
DRAW = "/srv/draw"
COLLECTED = "/var/lib/acct-collect/manifest.json"
OUT = "/logs/verifier"
WORK = "/var/grade/session"
WALLS = {"ingest": 300.0, "update": 120.0, "ask": 120.0, "export": 60.0}


class Lost(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_delivery():
    if not os.path.exists(COLLECTED):
        raise Lost("no collect manifest arrived")
    with open(COLLECTED) as fh:
        man = json.load(fh)
    short = []
    for rel, rec in man["files"].items():
        p = os.path.join("/app", rel)
        try:
            st = os.lstat(p)
        except OSError:
            short.append(rel)
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size != rec["size"]:
            short.append(rel)
    if short:
        raise Lost(f"{len(short)} delivered files missing or short (first: {short[0]})")
    return man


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


def write(name, data):
    with open(os.path.join(OUT, name), "w") as fh:
        fh.write(data)


def main():
    os.makedirs(OUT, exist_ok=True)
    result = {}
    try:
        with open(os.path.join(PRIVATE, "key", "draw.json")) as fh:
            info = json.load(fh)
        man = check_delivery()
        result["delivered"] = {
            "files": len(man["files"]),
            "removed": man.get("removed", [])[:50],
        }
        install(man)
        check_draw(info)
        if os.path.lexists(WORK):
            shutil.rmtree(WORK)
        os.makedirs(os.path.dirname(WORK), exist_ok=True)
        rec = run_service.session(DRAW, WORK, WALLS)
        result["session"] = {
            k: rec[k] for k in ("seconds", "walled", "rc", "swept", "index_bytes")
        }
        gold = score.read_jsonl(os.path.join(PRIVATE, "key", "gold.jsonl"))
        with open(os.path.join(PRIVATE, "key", "graph.json")) as fh:
            graph = json.load(fh)
        with open(os.path.join(PRIVATE, "key", "survival.json")) as fh:
            checks = json.load(fh)
        with open(os.path.join(PRIVATE, "anchors.json")) as fh:
            anchors = json.load(fh)
        answers = score.answers_by_id(rec["answers"])
        raw = score.raw_metrics(gold, answers, graph, checks, rec["graph"])
        reward, parts = score.reward(raw, anchors)
        result.update(reward=round(reward, 6), raw=raw, parts=parts)
        try:
            shutil.copy(
                os.path.join(WORK, "service.log"), os.path.join(OUT, "service.log")
            )
        except OSError:
            pass
        write("metrics.json", json.dumps(result, indent=1, sort_keys=True, default=str))
        write("reward.txt", f"{reward:.6f}\n")
        return 0
    except Lost as exc:
        result["lost"] = str(exc)
    except Exception:  # noqa: BLE001 - the grading failed; no reward is written
        result["error"] = traceback.format_exc()[-4000:]
    write("metrics.json", json.dumps(result, indent=1, sort_keys=True, default=str))
    return 1


if __name__ == "__main__":
    sys.exit(main())

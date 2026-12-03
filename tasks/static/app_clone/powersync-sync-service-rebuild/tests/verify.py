"""Check the delivered Fieldline service against the recorded expected results.

The service tree arrives at /app/fieldline, with the collect step's record of file modes beside
it. Each lane runs the service as its own unprivileged account against its own Postgres
cluster: validate calls per schema, then sessions of raw clients, then the two scale targets on
one lane alone. Units the service does not answer score 0; denominators come from the expected
results and never shrink. A fault of this check itself (its database will not start, its files
are unreadable) publishes no reward.
"""

import json
import os
import queue
import re
import stat
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import score
from harness import driver, families, lanes

TREE = "/app/fieldline"
COLLECT = "/var/lib/fsmaint/out/manifest.json"
LOGS = "/logs/verifier"
CASES = "/tests/private/cases.json"
GOLD = "/tests/private/gold.json"
WORK = "/var/lib/flgrade"
LANE_USERS = ["fl0", "fl1", "fl2", "fl3"]
SEAL = re.compile(rb"//# fl-seal [0-9a-f]{32}")
FAMILY_SECONDS = {"p1": 1500, "p1c": 1000, "p2": 1400, "p3": 1400, "p4": 800}
LIMITS = {"initial_s": 420.0, "lag_p95_s": 5.0, "rss_bytes": 2 << 30}
CAPS = {
    "connect": 120.0,
    "barrier": 60.0,
    "compact": 180.0,
    "episode": 600.0,
    "idle": 300.0,
}


def write_result(reward, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as f:
        f.write(score.dumps(metrics))
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="ascii") as f:
        f.write(f"{reward:.6f}\n")


def prepare_tree(notes):
    """Root-owned, read-only for everyone else, exec bits from the collect record. False if absent."""
    start = os.path.join(TREE, "start.sh")
    if not os.path.isdir(TREE) or os.path.islink(TREE) or not os.path.isfile(start):
        notes.append("no /app/fieldline/start.sh")
        return False
    modes = {}
    try:
        with open(COLLECT, encoding="utf-8") as f:
            for e in json.load(f).get("entries", []):
                modes[e["path"]] = int(e["mode"])
    except (OSError, ValueError, KeyError, TypeError):
        notes.append("no collect record; modes kept as delivered")
    root_real = os.path.realpath(TREE)
    for dirpath, dirnames, filenames in os.walk(TREE):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, TREE)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                target = os.readlink(p)
                real = os.path.realpath(p)
                if os.path.isabs(target) or not (
                    real == root_real or real.startswith(root_real + os.sep)
                ):
                    os.unlink(p)
                    notes.append("removed link leaving the tree: " + rel)
                continue
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                os.unlink(p)
                notes.append("removed special file: " + rel)
                continue
            os.lchown(p, 0, 0)
            if stat.S_ISDIR(st.st_mode):
                os.chmod(p, 0o755)
            else:
                mode = modes.get(rel, st.st_mode)
                os.chmod(p, 0o755 if mode & 0o111 else 0o644)
    os.chown(TREE, 0, 0)
    os.chmod(TREE, 0o755)
    os.chmod(start, 0o755)
    return True


def sealed_copies():
    """Files of the delivered tree that carry a seal mark of the reference's sealed files."""
    hits = []
    for dirpath, _, filenames in os.walk(TREE):
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                if os.path.islink(p) or os.path.getsize(p) > (64 << 20):
                    continue
                with open(p, "rb") as f:
                    if SEAL.search(f.read()):
                        hits.append(os.path.relpath(p, TREE))
            except OSError:
                continue
        if len(hits) >= 20:
            break
    return hits


def run_parallel(lane_objs, items, fn, seconds):
    """fn(lane, item, deadline) for every item across the lanes, until the family's time is up."""
    q = queue.Queue()
    for it in items:
        q.put(it)
    out = {}
    lock = threading.Lock()
    deadline = time.monotonic() + seconds

    def worker(lane):
        while True:
            try:
                key, item = q.get_nowait()
            except queue.Empty:
                return
            if time.monotonic() > deadline:
                res = {"error": "not reached in time"}
            else:
                try:
                    res = fn(lane, item, deadline)
                except Exception as e:  # noqa: BLE001 - a session that broke the harness counts as unanswered
                    res = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
            with lock:
                out[key] = res

    threads = [threading.Thread(target=worker, args=(lane,)) for lane in lane_objs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def strip(rec):
    """A session record without its line bodies, for the metrics file."""
    if not isinstance(rec, dict):
        return rec
    return {
        k: rec.get(k) for k in ("error", "failed_at", "seconds", "notes", "ready_s")
    }


def main():
    t0 = time.monotonic()
    with open(CASES, encoding="utf-8") as f:
        cases = json.load(f)
    with open(GOLD, encoding="utf-8") as f:
        expected = json.load(f)
    notes = []
    metrics = {"notes": notes, "families": {}, "failures": {}, "timing": {}}
    # Denominators come from the expected results alone; every unit starts at 0.
    parts, _ = score.score_p1(expected["p1"], {})
    for fam in ("p1c", "p3", "p4"):
        parts[fam] = (0.0, sum(len(e["units"]) for e in expected[fam].values()))
    parts["p2"] = (0.0, sum(len(e["truth"]) for e in expected["p2"].values()))
    parts["p5"] = (0.0, 2)

    if not prepare_tree(notes):
        r, metrics["families"] = score.reward(parts)
        write_result(r, metrics)
        return 0
    hits = sealed_copies()
    if hits:
        notes.append(
            "the tree holds files copied from the sealed reference: "
            + ", ".join(hits[:5])
        )
        metrics["sealed_copies"] = hits
        write_result(0.0, metrics)
        return 0

    argv = ["/bin/bash", os.path.join(TREE, "start.sh")]
    lane_objs = [
        lanes.Lane(i, WORK, argv, user=LANE_USERS[i]) for i in range(len(LANE_USERS))
    ]
    for lane in lane_objs:
        lane.setup()

    def caps_until(deadline):
        """Session limits that also end the session when its family's time is up."""
        left = max(10.0, deadline - time.monotonic())
        return driver.Caps(
            **dict(
                CAPS,
                connect=min(CAPS["connect"], left),
                episode=min(CAPS["episode"], left),
            )
        )

    try:
        # P1: validate calls, one service per schema.
        t = time.monotonic()
        groups = {}
        for d in cases["p1"]:
            if d["id"] in expected["p1"]:
                groups.setdefault(d["schema"], []).append((d["id"], d["doc"]))
        items = [
            (sid, (cases["schemas"][sid], docs)) for sid, docs in sorted(groups.items())
        ]
        items = [
            (sid, (schema, docs, cases["deploy"][sid])) for sid, (schema, docs) in items
        ]
        got = run_parallel(
            lane_objs,
            items,
            lambda lane, it, dl: families.validate_group(
                lane, it[0], it[1], it[2], deadline=dl
            ),
            FAMILY_SECONDS["p1"],
        )
        cand_p1 = {}
        for res in got.values():
            if isinstance(res, dict):
                cand_p1.update(res)
        p1_parts, fails = score.score_p1(expected["p1"], cand_p1)
        parts.update(p1_parts)
        metrics["failures"]["p1"] = fails
        metrics["timing"]["p1"] = round(time.monotonic() - t, 1)

        by_id = {}
        for fam in ("p1c", "p2", "p3", "p4"):
            for c in cases[fam]:
                by_id[c["id"]] = c

        def sessions(fam, mode, capture):
            t1 = time.monotonic()
            items = [(cid, by_id[cid]) for cid in sorted(expected[fam])]
            out = run_parallel(
                lane_objs,
                items,
                lambda lane, case, dl: families.session(
                    lane, case, mode=mode, capture=capture, caps=caps_until(dl)
                ),
                FAMILY_SECONDS[fam],
            )
            metrics["timing"][fam] = round(time.monotonic() - t1, 1)
            metrics.setdefault("sessions", {})[fam] = {
                k: strip(v) for k, v in sorted(out.items())
            }
            return out

        recs = sessions("p1c", "plain", True)
        parts["p1c"], metrics["failures"]["p1c"] = score.score_labelled(
            "p1c", expected["p1c"], recs, partial=score.p1c_partial
        )
        recs = sessions("p2", "plain", False)
        parts["p2"], metrics["failures"]["p2"] = score.score_p2(expected["p2"], recs)
        recs = sessions("p3", "plain", False)
        parts["p3"], metrics["failures"]["p3"] = score.score_labelled(
            "p3", expected["p3"], recs
        )
        recs = sessions("p4", "plain", True)
        parts["p4"], metrics["failures"]["p4"] = score.score_p4(
            expected["p4"], recs, by_id
        )

        # P5: alone on one lane.
        t = time.monotonic()
        res = families.scale(
            lane_objs[0],
            cases["p5"],
            LIMITS["initial_s"],
            LIMITS["lag_p95_s"],
            LIMITS["rss_bytes"],
        )
        parts["p5"], metrics["failures"]["p5"] = score.score_p5(res, LIMITS)
        metrics["timing"]["p5"] = round(time.monotonic() - t, 1)
    finally:
        for lane in lane_objs:
            lane.teardown()
    r, fractions = score.reward(parts)
    metrics["families"] = fractions
    metrics["units"] = {k: [round(v[0], 3), v[1]] for k, v in parts.items()}
    metrics["timing"]["total"] = round(time.monotonic() - t0, 1)
    write_result(r, metrics)
    return 0


if __name__ == "__main__":
    sys.exit(main())

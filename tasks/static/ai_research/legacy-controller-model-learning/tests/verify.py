"""Grade the SH-40 controller program in /app/emu against the reference sessions.

Reads only /tests (the sessions and their reference responses) and the declared artifacts
(/app/emu and /var/lib/rig-report). Writes /logs/verifier/reward.txt and metrics.json.
A fault in the grader's own inputs ends with a non-zero status and no reward.
"""

from __future__ import annotations

import json
import lzma
import os
import stat
import sys
import threading
import time

sys.path.insert(0, "/tests")

from verifier.runner import PROGRAM, Lane
from verifier.score import WEIGHTS, reward, session_credit

SESSIONS = "/tests/private/sessions.jsonl.xz"
LOGS = "/logs/verifier"
EMU = "/app/emu"
REPORT = "/var/lib/rig-report/report.json"
LANES = [f"emu{i}" for i in range(1, 9)]
FAIL_FAST = 200
WALL_BUDGET = 4800.0
FAMILY_SIZES = {"F1": 450, "F2": 750, "F3": 750, "F4": 450, "F5": 600}


def write_result(r: float, metrics: dict):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{r:.6f}\n")


def load_sessions() -> list[dict]:
    with lzma.open(SESSIONS, "rt", encoding="ascii") as f:
        sessions = [json.loads(line) for line in f if line.strip()]
    sizes = {fam: 0 for fam in FAMILY_SIZES}
    for s in sessions:
        sizes[s["family"]] += 1
        if len(s["inputs"]) != len(s["responses"]) or not s["checkpoints"]:
            raise ValueError(f"session {s['id']} is inconsistent")
    if sizes != FAMILY_SIZES:
        raise ValueError(f"family sizes {sizes}")
    return sessions


def prepare_program() -> str | None:
    """Make the delivered folder root-owned and read-only for the lane users, with execute
    permission on the entry point and on every script or ELF file in it. Returns a reason when
    there is no runnable program."""
    if not os.path.isdir(EMU) or os.path.islink(EMU):
        return "no /app/emu folder"
    if not os.path.lexists(PROGRAM):
        return "no /app/emu/run"
    for root, dirs, files in os.walk(EMU, followlinks=False):
        for name in dirs + files:
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                os.lchown(path, 0, 0)
                continue
            if stat.S_ISDIR(st.st_mode):
                os.chown(path, 0, 0)
                os.chmod(path, 0o755)
                continue
            if not stat.S_ISREG(st.st_mode):
                os.unlink(path)
                continue
            os.chown(path, 0, 0)
            mode = 0o644
            try:
                with open(path, "rb") as f:
                    head = f.read(4)
            except OSError:
                head = b""
            if head[:2] == b"#!" or head == b"\x7fELF" or path == PROGRAM:
                mode = 0o755
            os.chmod(path, mode)
    os.chown(EMU, 0, 0)
    os.chmod(EMU, 0o755)
    real = os.path.realpath(PROGRAM)
    if not os.path.isfile(real):
        return "/app/emu/run is not a file"
    return None


def main() -> int:
    t0 = time.monotonic()
    try:
        sessions = load_sessions()
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
        print(f"grader input fault: {e}", file=sys.stderr)
        return 1
    report = None
    try:
        with open(REPORT) as f:
            report = json.load(f)
    except (OSError, ValueError):
        report = None
    metrics: dict = {"rig_report": report}
    missing = prepare_program()
    if missing:
        metrics.update({"program": missing, "families": {f: 0.0 for f in WEIGHTS}})
        write_result(0.0, metrics)
        return 0

    results: list[tuple[float, int, int, int, str] | None] = [None] * len(sessions)
    next_index = [0]
    lock = threading.Lock()
    stop = {"fail_fast": False, "wall": False}

    def worker(lane: Lane):
        while True:
            with lock:
                if stop["fail_fast"] or stop["wall"]:
                    return
                i = next_index[0]
                if i >= len(sessions):
                    return
                next_index[0] += 1
            s = sessions[i]
            answered, end = lane.run(s["inputs"])
            earned = session_credit(s["responses"], answered, s["checkpoints"])
            match = sum(1 for a, r in zip(answered, s["responses"]) if a == r)
            first = next(
                (j for j, (a, r) in enumerate(zip(answered, s["responses"])) if a != r),
                len(s["inputs"]),
            )
            with lock:
                results[i] = (
                    earned / len(s["checkpoints"]),
                    match,
                    first,
                    sum(1 for a in answered if a is not None),
                    end,
                )
                done = [r for r in results[:FAIL_FAST] if r is not None]
                if (
                    len(done) == FAIL_FAST
                    and next_index[0] >= FAIL_FAST
                    and all(r[3] == 0 for r in done)
                ):
                    stop["fail_fast"] = True
                if time.monotonic() - t0 > WALL_BUDGET:
                    stop["wall"] = True

    threads = [
        threading.Thread(target=worker, args=(Lane(u),), daemon=True) for u in LANES
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    fam_scores: dict[str, list[float]] = {f: [] for f in WEIGHTS}
    ends: dict[str, int] = {}
    steps = matched = 0
    first_div = []
    for s, res in zip(sessions, results):
        steps += len(s["inputs"])
        if res is None:
            ends["not-run"] = ends.get("not-run", 0) + 1
            continue
        score, match, first, _, end = res
        fam_scores[s["family"]].append(score)
        matched += match
        first_div.append(first)
        kind = end.split("-at-")[0]
        ends[kind] = ends.get(kind, 0) + 1
    r = reward(fam_scores, FAMILY_SIZES)
    metrics.update(
        {
            "reward": round(r, 6),
            "families": {
                f: round(sum(v) / FAMILY_SIZES[f], 6) for f, v in fam_scores.items()
            },
            "weights": WEIGHTS,
            "sessions_run": sum(1 for x in results if x is not None),
            "response_match_rate": round(matched / steps, 6) if steps else 0.0,
            "median_first_divergence": sorted(first_div)[len(first_div) // 2]
            if first_div
            else 0,
            "session_ends": ends,
            "stopped_early": stop,
            "grading_seconds": round(time.monotonic() - t0, 1),
        }
    )
    write_result(r, metrics)
    return 0


if __name__ == "__main__":
    sys.exit(main())

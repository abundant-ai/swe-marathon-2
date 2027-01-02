"""Run one service tree through the grading session on this machine (no privilege drop) and score it.

Usage: python3 -I checks/session.py APP_DIR DRAW_DIR WORK_DIR [--anchors FILE] [--walls ingest,update,ask,export]

DRAW_DIR holds served/ (the export, night-1 to night-5, requests-*.jsonl) and key/ (gold.jsonl,
graph.json, survival.json). The walls default to the brief's. Prints the raw metrics and each
command's seconds, and the reward when anchors are given.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
import score


def run(cmd, wall, log):
    t0 = time.monotonic()
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
    }
    with open(log, "ab") as fh:
        p = subprocess.Popen(
            cmd, stdout=fh, stderr=subprocess.STDOUT, env=env, start_new_session=True
        )
        try:
            rc = p.wait(timeout=wall)
            walled = False
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            rc, walled = p.wait(), True
    return {"rc": rc, "seconds": round(time.monotonic() - t0, 2), "walled": walled}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app")
    ap.add_argument("draw")
    ap.add_argument("work")
    ap.add_argument("--anchors")
    ap.add_argument("--walls", default="300,120,120,60")
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args()
    w_ingest, w_update, w_ask, w_export = (float(x) for x in a.walls.split(","))
    served = os.path.join(a.draw, "served")
    key = os.path.join(a.draw, "key")
    if os.path.exists(a.work):
        shutil.rmtree(a.work)
    os.makedirs(a.work)
    index = os.path.join(a.work, "index")
    log = os.path.join(a.work, "service.log")
    tool = [a.python, os.path.join(a.app, "bin", "acctgraph")]
    timing = {}
    answers = []
    timing["ingest"] = run(
        tool + ["ingest", os.path.join(served, "snapshot"), "--index", index],
        w_ingest,
        log,
    )
    for k in score.SETS:
        if k > 1:
            timing[f"update{k - 1}"] = run(
                tool
                + ["update", os.path.join(served, f"night-{k - 1}"), "--index", index],
                w_update,
                log,
            )
        for b in "ab":
            out = os.path.join(a.work, f"ask{k}{b}", "answers.jsonl")
            os.makedirs(os.path.dirname(out))
            timing[f"ask{k}{b}"] = run(
                tool
                + [
                    "ask",
                    "--index",
                    index,
                    "--requests",
                    os.path.join(served, f"requests-{k}{b}.jsonl"),
                    "--out",
                    out,
                ],
                w_ask,
                log,
            )
            answers.append(out)
    graph_dir = os.path.join(a.work, "graph")
    timing["export"] = run(
        tool + ["export", "--index", index, "--out", graph_dir], w_export, log
    )
    gold = score.read_jsonl(os.path.join(key, "gold.jsonl"), max_bytes=1 << 30)
    with open(os.path.join(key, "graph.json")) as f:
        graph = json.load(f)
    with open(os.path.join(key, "survival.json")) as f:
        checks = json.load(f)
    raw = score.raw_metrics(
        gold,
        score.answers_by_id(answers, {g["id"] for g in gold}),
        graph,
        checks,
        graph_dir,
    )
    out = {"timing": timing, "raw": raw}
    if a.anchors:
        with open(a.anchors) as f:
            out["reward"], out["parts"] = score.reward(raw, json.load(f))
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Run the reference predictor locally on every batch of the staged private set and score it.

Builds solution/model the way solve.sh does (into experiment/oracle/), runs `predict` on each of the
20 batches, reports each batch's CPU time and the score from tests/verifier/scoring.py. Needs the
staged private material (scripts/stage.py). No Docker; the unprivileged runner is not used.

Usage: python3 checks/oracle_local.py
"""

from __future__ import annotations

import json
import resource
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "tests"))

from verifier import scoring


def main() -> int:
    out = TASK / "experiment" / "oracle"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    model = TASK / "solution" / "model"
    subprocess.run(
        [
            "c++",
            "-std=c++17",
            "-O2",
            f"-I{model}",
            "-o",
            str(out / "wr2sim"),
            str(model / "archsim.cc"),
        ],
        check=True,
    )
    shutil.copytree(TASK / "environment" / "wr2kit" / "wr2kit", out / "wr2kit")
    shutil.copyfile(model / "card.py", out / "card.py")
    shutil.copyfile(TASK / "solution" / "predict", out / "predict")
    (out / "predict").chmod(0o755)
    private = TASK / "tests" / "private"
    truth = json.loads((private / "truth.json").read_text())
    lines = {}
    for line in (private / "cases.jsonl").read_text().splitlines():
        lines[json.loads(line)["id"]] = line + "\n"
    preds: dict = {}
    worst = 0.0
    for n, ids in enumerate(truth["shards"]):
        with tempfile.TemporaryDirectory() as tmp:
            inp, res = Path(tmp) / "in.jsonl", Path(tmp) / "out.jsonl"
            inp.write_text("".join(lines[i] for i in ids))
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            subprocess.run(
                [sys.executable, str(out / "predict"), str(inp), str(res)],
                check=True,
                cwd=tmp,
            )
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
            worst = max(worst, cpu)
            for row in map(json.loads, res.read_text().splitlines()):
                preds[row["id"]] = row["cycles"]
        print(f"batch {n:2d}: {len(ids)} schedules, {cpu:.2f} CPU-s")
    r = scoring.score(truth["sets"], truth["pairs"], preds)
    print(
        json.dumps({k: r[k] for k in ("reward", "N", "T", "K", "pairs", "kernels")}),
        f"worst batch {worst:.2f} s",
    )
    return 0 if r["reward"] == 1.0 else 1


if __name__ == "__main__":
    sys.exit(main())

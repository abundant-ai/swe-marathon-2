"""Collect every run behind the report into ``/app/experiments/results.json``.

The input is a manifest of log files (``--manifests``); each log was written by
``python -m runner run --out`` and is copied into ``/app/experiments/logs``
unchanged, gzip-compressed when large.  ``results.json`` records, for every run,
the learner, task, regime as it was recorded in the log, seed, steps, score and
the log path relative to ``/app/experiments``.

Clean runs have no regime, so they are listed under ``clean_runs`` instead of
``runs``; both lists have the same record shape.

    python experiments/build_results.py --manifests experiments/manifest_final.txt
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "experiments" / "logs"
COMPRESS_ABOVE = 4 * 1024 * 1024


def store(source: Path) -> Path:
    """Copy a run's log into ``logs``, compressing it when it is large."""
    LOGS.mkdir(parents=True, exist_ok=True)
    if source.stat().st_size > COMPRESS_ABOVE:
        target = LOGS / (source.name + ".gz")
        with gzip.open(target, "wb") as handle:
            handle.write(source.read_bytes())
        source.unlink()
        return target
    target = LOGS / source.name
    if source.resolve() != target.resolve():
        target.write_bytes(source.read_bytes())
    return target


def record(source: Path, stored: Path) -> dict:
    """One entry of ``results.json`` built from one log file."""
    runs = json.loads(
        gzip.decompress(stored.read_bytes())
        if stored.suffix == ".gz"
        else stored.read_bytes()
    )
    run = runs[0]
    return {
        "learner": run["learner"].split(".")[-1],
        "task": run["task"],
        "regime": run["regime"],
        "seed": run["seed"],
        "steps": run["steps"],
        "score": run["score"],
        "log": str(stored.relative_to(ROOT / "experiments")),
    }


def main() -> int:
    """Read the manifests, store the logs and write ``results.json``."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifests", nargs="+", required=True)
    parser.add_argument("--out", default=str(ROOT / "experiments" / "results.json"))
    args = parser.parse_args()

    sources = []
    for manifest in args.manifests:
        sources += [
            Path(line.strip())
            for line in Path(manifest).read_text().splitlines()
            if line.strip()
        ]
    records = [record(source, store(source)) for source in sources]

    hard = [entry for entry in records if entry["regime"] is not None]
    clean = [entry for entry in records if entry["regime"] is None]
    hard.sort(
        key=lambda entry: (
            entry["learner"],
            entry["task"],
            entry["regime"],
            entry["seed"],
        )
    )
    clean.sort(key=lambda entry: (entry["learner"], entry["task"], entry["seed"]))
    Path(args.out).write_text(json.dumps({"runs": hard, "clean_runs": clean}, indent=1))
    print(f"{len(hard)} hard runs, {len(clean)} clean runs -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

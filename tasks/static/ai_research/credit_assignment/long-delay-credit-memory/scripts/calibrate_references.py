"""Measure the reference agents' frontiers on the private rows and write ``tests/private/reference_results.json``.

Each reference agent runs through the verifier's own runner and sandbox, with
the same limits as a submitted agent, by wrapping it in a two-line
``delay_agent`` package. A row's reference frontier ``F_ref`` is the largest
frontier any reference agent reaches on it.

    # the real calibration: on the GPU machine, all agents, all rows, 3 seeds
    python scripts/calibrate_references.py --device gpu --workers 4
    # a partial CPU measurement (marked provisional)
    python scripts/calibrate_references.py --device cpu --workers 1 --agents ppo_gae --rows C1 --max-rung 100 --seeds 1
    # no measurement at all: write F_ref = 0 for every row, marked provisional
    python scripts/calibrate_references.py --provisional-zero

Without ``--device gpu``, all agents, all rows, and 3 seeds, the file is marked
``"provisional": true`` and ``scripts/package.py`` refuses it unless given
``--allow-provisional``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from delay_lab.references import REFERENCE_AGENTS  # noqa: E402
from verifier import config as config_module  # noqa: E402
from verifier import schedule, scoring  # noqa: E402
from verifier.ladder import load  # noqa: E402
from verifier.runner import Runner  # noqa: E402
from verifier.sandbox import make_slots  # noqa: E402

SHIM = '"""Wraps a delay_lab reference agent."""\nfrom delay_lab.references import load_agent\n\ntrain = load_agent({name!r})\n'


def stage_library(dest: Path) -> Path:
    import shutil
    lib = dest / "verifier-lib"
    if lib.exists():
        shutil.rmtree(lib)
    (lib / "delay_lab").mkdir(parents=True)
    for name in ("__init__.py", "types.py"):
        shutil.copy(ROOT / "common" / "delay_lab" / name, lib / "delay_lab" / name)
    shutil.copytree(ROOT / "common" / "delay_lab" / "references", lib / "delay_lab" / "references",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "tests" / "verifier" / "worker.py", lib / "worker.py")
    return lib


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--agents", default=",".join(REFERENCE_AGENTS))
    p.add_argument("--rows", default="")
    p.add_argument("--max-rung", type=int, default=2000)
    p.add_argument("--seeds", type=int, default=3)
    p.add_argument("--device", choices=("cpu", "gpu"), default="gpu")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--agent-python", default=sys.executable)
    p.add_argument("--sandbox-user", default="")
    p.add_argument("--work", type=Path, default=ROOT / "experiment" / "calibration")
    p.add_argument("--output", type=Path, default=ROOT / "tests" / "private" / "reference_results.json")
    p.add_argument("--provisional-zero", action="store_true")
    args = p.parse_args()

    ladder = load(ROOT / "tests" / "private" / "ladder.json")
    if args.provisional_zero:
        data = {"provisional": True, "note": "not measured; F_ref = 0, so the floor of 50 applies to every row",
                "rows": {r.name: {"frontier": 0, "by_agent": {}} for r in ladder.rows}}
        args.output.write_text(json.dumps(data, indent=1) + "\n")
        return 0
    cfg = config_module.load(overrides={"workers": args.workers, "device": args.device})
    agents = [a for a in args.agents.split(",") if a]
    wanted = [r for r in ladder.rows if not args.rows or r.name in args.rows.split(",")]
    rows = [dataclasses.replace(r, rungs=tuple((c, i) for c, i in r.rungs if c <= args.max_rung)) for r in wanted]
    seeds = ladder.seeds(args.seeds)
    users = [u for u in args.sandbox_user.split(",") if u]
    lim = cfg.limits
    slots = make_slots(lim.workers, lim.cores_per_slot, users, lim.device == "gpu", lim.gpu_percent, lim.gpu_memory)
    args.work.mkdir(parents=True, exist_ok=True)
    lib = stage_library(args.work)
    previous = json.loads(args.output.read_text()) if args.output.exists() else {}
    by_row: dict[str, dict] = {r.name: {"by_agent": {}} for r in ladder.rows}
    for name, entry in previous.get("rows", {}).items():
        if name in by_row:
            by_row[name]["by_agent"] = dict(entry.get("by_agent", {}))
    for agent in agents:
        app = args.work / f"app-{agent}"
        (app / "delay_agent").mkdir(parents=True, exist_ok=True)
        (app / "delay_agent" / "__init__.py").write_text(SHIM.format(name=agent))
        runner = Runner(lim, slots, args.agent_python, lib / "worker.py", lib, app, args.work / f"runs-{agent}")
        started = time.time()
        states, _ = schedule.run_ladder(ladder, runner.run_many, seeds, cfg.scoring.solved_threshold, rows, [],
                                        progress=lambda m: print(f"[{agent}] {m}", flush=True))
        for name, state in states.items():
            results = state.results()
            runs = [{"rung": c, "seed": o.seed, "status": o.status, "normalized_return": o.normalized_return,
                     "train_seconds": o.metrics.get("train_seconds")}
                    for c, t in state.trials.items() for o in t.outcomes]
            by_row[name]["by_agent"][agent] = {
                "frontier": scoring.frontier(results), "rungs_attempted": [c for c, _ in state.row.rungs],
                "device": args.device, "seeds": args.seeds, "runs": runs,
                "measured": time.strftime("%Y-%m-%d"), "minutes": round((time.time() - started) / 60, 1)}
        print(f"[{agent}] done in {(time.time() - started) / 60:.1f} min", flush=True)
    complete = (args.device == "gpu" and args.seeds >= 3 and set(agents) == set(REFERENCE_AGENTS)
                and args.max_rung >= 2000 and len(wanted) == len(ladder.rows))
    out = {"provisional": not complete,
           "note": "F_ref per row is the best frontier over the reference agents measured so far",
           "rows": {name: {"frontier": max((a["frontier"] for a in v["by_agent"].values()), default=0), **v}
                    for name, v in by_row.items()}}
    args.output.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({n: v["frontier"] for n, v in out["rows"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

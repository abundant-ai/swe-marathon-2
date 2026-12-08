"""Train delay_agent on public instances and append one results record per run.

    PYTHONPATH=/app python experiments/run_instances.py --set map --seeds 0,1,2 --out experiments/out/map.jsonl
    PYTHONPATH=/app python experiments/run_instances.py --instances key_door/d98-scale1-unseen --seeds 0 \
        --variant no_optimism --out experiments/out/ablation.jsonl

Each record is ``delay_lab.results.make_record`` plus the 95% interval half-width
of the normalized return, decision accuracy, the agent's value gap and the exact
gap at the delayed decision, training time, and peak resident memory. A run whose
normalized return is below 0.9 is followed by runs on its memory twin and credit
twin with the same seed, and the record gets a ``failure`` label: ``credit`` when
only the memory twin is solved, ``memory`` when only the credit twin is, ``both``
otherwise.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import resource
import time
from pathlib import Path

from delay_agent.config import CONFIG
from delay_agent.train import train
from delay_lab import catalog
from delay_lab.driver import train_and_evaluate
from delay_lab.references import load_agent
from delay_lab.results import make_record

SETS = {
    "map": [
        "passive_tmaze/L10", "passive_tmaze/L100", "passive_tmaze/L500", "passive_tmaze/L1500",
        "active_tmaze/L10", "active_tmaze/L100", "active_tmaze/L500", "active_tmaze/L1500",
        "active_tmaze/L250-noshaping",
        "delayed_tmaze/m5-c100-marked-s1", "delayed_tmaze/m5-c500-marked-s1", "delayed_tmaze/m5-c1000-marked-s1",
        "delayed_tmaze/m5-c2000-marked-s1",
        "delayed_tmaze/m250-c100-s0.5", "delayed_tmaze/m250-c500-s0.5", "delayed_tmaze/m250-c2000-s0.5",
        "delayed_tmaze/m1000-c1000-s0.5", "delayed_tmaze/m1000-c2000-s0.5",
        "key_door/d98-scale1-unseen", "key_door/d498-scale1-unseen", "key_door/d998-scale1-unseen",
        "key_door/d1998-scale1-unseen", "key_door/d498-scale2-unseen", "key_door/d1998-scale1-visible",
        "causal_switch/k4-d99-s1", "causal_switch/k4-d999-s1", "causal_switch/k4-d1999-s1",
        "causal_switch/k8-d1999-s2", "causal_switch/k4-d500to1000-s1", "causal_switch/k4-d1000to1999-s1",
        "causal_switch/k4-d1999-s1-split4",
    ],
    "contrast": ["passive_tmaze/L10", "passive_tmaze/L50", "active_tmaze/L10", "active_tmaze/L50"],
    "ablation": ["active_tmaze/L100", "delayed_tmaze/m5-c500-marked-s1", "key_door/d498-scale1-unseen",
                 "causal_switch/k4-d999-s1"],
}
VARIANTS = {
    "full": {},
    "no_optimism": {"optimism_visits": 0},  # no optimistic values at event states while exploring
    "no_pooling": {"z_thresholds": (0.0,) * 7, "min_cell_count": 1},  # every cell keeps its own mean
    "one_event": {"max_events": 1},  # memory of the first observation only
}


def run(name: str, seed: int, variant: str, reference: str = "") -> dict:
    inst = catalog.get(name)
    config = dataclasses.replace(CONFIG, **VARIANTS[variant])

    def agent(spec, env, s):
        return train(spec, env, s, config)

    if reference:
        agent = load_agent(reference)

    started = time.perf_counter()
    result = train_and_evaluate(agent, inst, seed)
    ev = result.evaluation
    q = inst.exact()
    record = make_record(
        inst, seed, reference or ("delay_agent" if variant == "full" else f"delay_agent:{variant}"),
        ev.normalized_return,
        ci_half_width=1.96 * ev.normalized_stderr, decision_accuracy=ev.decision_accuracy, value_gap=ev.value_gap,
        exact_gap=ev.exact_gap, memory_length=q.memory_length, credit_length=q.credit_length,
        train_seconds=result.train_seconds, wall_seconds=time.perf_counter() - started,
        peak_rss_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    if variant == "full" and not reference and ev.normalized_return < 0.9:
        twins = {}
        for kind in ("memory", "credit"):
            twin = inst.twin(kind)
            twins[kind] = train_and_evaluate(train, twin, seed).evaluation.normalized_return
        record["twin_normalized_returns"] = twins
        mem_ok, credit_ok = twins["memory"] >= 0.9, twins["credit"] >= 0.9
        record["failure"] = "credit" if mem_ok and not credit_ok else "memory" if credit_ok and not mem_ok else "both"
    return record


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set", choices=sorted(SETS))
    p.add_argument("--instances", default="")
    p.add_argument("--seeds", default="0,1,2")
    p.add_argument("--variant", choices=sorted(VARIANTS), default="full")
    p.add_argument("--reference", default="", help="run a delay_lab reference agent instead (no time limit)")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    names = SETS[args.set] if args.set else [n for n in args.instances.split(",") if n]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if args.out.exists():
        for line in args.out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["instance"], r["seed"], r["agent"]))
    agent_name = args.reference or ("delay_agent" if args.variant == "full" else f"delay_agent:{args.variant}")
    for name in names:
        for seed in (int(s) for s in args.seeds.split(",")):
            if (name, seed, agent_name) in done:
                continue
            record = run(name, seed, args.variant, args.reference)
            with args.out.open("a") as handle:
                handle.write(json.dumps(record) + "\n")
            print(f"{name} seed {seed} {args.variant}: {record['normalized_return']:.3f} "
                  f"({record['train_seconds']:.0f} s){' ' + record['failure'] if 'failure' in record else ''}",
                  flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

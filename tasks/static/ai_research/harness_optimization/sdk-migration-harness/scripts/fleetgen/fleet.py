"""Generate the fleet.

    python3 fleet.py staging              # the staging services, shipped in the working image
    python3 fleet.py private PLUGIN.py    # the rest of the fleet, baked into the grader only

Staging is drawn from a fixed public seed with phrasing bank 1. The private fleet comes from a
plugin module (kept out of the repository) that supplies its seed, service names, styles, phrasing
banks and scenario strategy. Both write every service's 2.x tree, the files the gold migration
changes (into solution/gold/<fingerprint>/, keyed by the 2.x tree's fingerprint), the scenarios with what the gold migration does,
and the checks kept after mutation. A report of every service goes to experiment/.
"""

from __future__ import annotations

import importlib.util
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

import bank1
from engine import TASK, Strategy, build, draw_spec, fingerprint, write_tree

STAGING_SEED = 20261119
STAGING = [
    ("dock-billing", "F1"),
    ("parcel-desk", "F1"),
    ("batch-fees", "F2"),
    ("wallet-runs", "F2"),
    ("proof-feed", "F3"),
    ("linehaul-events", "F3"),
    ("claims-office", "F5"),
    ("booking-desk", "F5"),
]
STAGING_PEERS = [
    "finance-feed",
    "notify-hub",
    "customer-portal",
    "ops-dashboard",
    "partner-bridge",
    "invoice-runner",
]


def load_plugin(path: str):
    spec = importlib.util.spec_from_file_location("fleet_plugin", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def emit(
    built, service_root: Path, cases_path: Path, gold_dir: Path, labels: bool
) -> dict:
    """Write the service, its gold migration and its cases. Without `labels` (the staging cell),
    a check names only its scenario and observation."""
    write_tree(service_root / built.spec.name, built.v2)
    fp = fingerprint(built.v2)
    target = gold_dir / fp
    if target.exists():
        shutil.rmtree(target)
    write_tree(
        target,
        {rel: text for rel, text in built.gold.items() if built.v2.get(rel) != text},
    )
    cases = {
        "service": built.spec.name,
        "calls": built.report["calls"],
        "limit": built.report["limit"],
        "scenarios": [
            {k: v for k, v in s.items() if k != "target"} for s in built.scenarios
        ],
        "expect": built.expect,
        "checks": built.checks
        if labels
        else [
            {"scenario": c["scenario"], "observe": c["observe"]} for c in built.checks
        ],
    }
    if labels:
        cases.update(style=built.spec.style, fingerprint=fp)
    cases_path.parent.mkdir(parents=True, exist_ok=True)
    cases_path.write_text(
        json.dumps(cases, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    return built.report


def main(argv: list[str]) -> int:
    which = argv[1]
    reports = []
    with tempfile.TemporaryDirectory() as scratch:
        if which == "staging":
            rng = random.Random(STAGING_SEED)
            root = TASK / "environment" / "staging"
            for index, (name, style) in enumerate(STAGING):
                wave = 1 + index % 3
                spec = draw_spec(rng, bank1, name, style, wave, False, STAGING_PEERS)
                built = build(spec, Strategy(rng, name), rng, Path(scratch) / name)
                reports.append(
                    emit(
                        built,
                        root,
                        root / "cell" / f"{name}.json",
                        TASK / "solution" / "gold",
                        labels=False,
                    )
                )
                print(json.dumps(built.report)[:400], flush=True)
            (root / "limits.json").write_text(
                json.dumps(
                    {
                        r["service"]: {"limit": r["limit"], "calls": r["calls"]}
                        for r in reports
                    },
                    indent=1,
                    sort_keys=True,
                )
                + "\n"
            )
        elif which == "private":
            plugin = load_plugin(argv[2])
            rng = random.Random(plugin.SEED)
            out = TASK / "tests" / "private"
            for generated in (out / "fleet", out / "cases"):
                if generated.exists():
                    shutil.rmtree(generated)
            for index, (name, style) in enumerate(plugin.SERVICES):
                bank = plugin.BANKS[index % len(plugin.BANKS)]
                wave = 1 + index % 3
                spec = draw_spec(rng, bank, name, style, wave, True, plugin.PEERS)
                built = build(
                    spec, plugin.Strategy(rng, name), rng, Path(scratch) / name
                )
                reports.append(
                    emit(
                        built,
                        out / "fleet",
                        out / "cases" / f"{name}.json",
                        TASK / "solution" / "gold",
                        labels=True,
                    )
                )
                print(json.dumps(built.report)[:400], flush=True)
        else:
            raise SystemExit(__doc__)
    report_dir = TASK / "experiment"
    report_dir.mkdir(exist_ok=True)
    (report_dir / f"fleet-report-{which}.json").write_text(
        json.dumps(reports, indent=1) + "\n"
    )
    bad = [r for r in reports if r["problems"]]
    for r in bad:
        print(r["service"], *r["problems"], sep="\n  ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

"""Generate staging service sources or a private release into a fresh external directory."""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import tempfile
from pathlib import Path
from types import ModuleType

sys.dont_write_bytecode = True

import bank1
from engine import Strategy, build, draw_spec, fingerprint

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))

from external_paths import (
    external,
    external_file,
    fresh_directory,
    load_file,
    require_missing,
    save_file,
)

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


def load_plugin(path: Path):
    module = ModuleType("fleet_plugin")
    module.__file__ = str(path)
    exec(compile(load_file(path), str(path), "exec"), module.__dict__)  # noqa: S102
    return module


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = Path(rel)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ValueError(f"invalid generated file name: {rel}")
        save_file(root / path, text.encode())


def save_json(path: Path, data) -> None:
    save_file(path, (json.dumps(data, indent=1, sort_keys=True) + "\n").encode())


def emit(built, service_root: Path, cases_path: Path, gold_dir: Path) -> dict:
    """Write a private service, its gold migration, and its graded cases."""
    write_tree(service_root / built.spec.name, built.v2)
    fp = fingerprint(built.v2)
    target = gold_dir / fp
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
        "checks": built.checks,
        "style": built.spec.style,
        "fingerprint": fp,
    }
    save_json(cases_path, cases)
    return built.report


def generate(which: str, output: Path, report: Path, plugin_path: Path | None) -> int:
    if which not in {"staging", "private"} or (which == "private") != (
        plugin_path is not None
    ):
        raise ValueError("private generation requires an external plugin")
    output, report = external(output), external(report)
    if output == report:
        raise ValueError("output and report must be disjoint")
    require_missing(output)
    require_missing(report)
    if which == "private":
        plugin = load_plugin(external_file(plugin_path))
        seed, services, peers = plugin.SEED, plugin.SERVICES, plugin.PEERS
    else:
        seed, services, peers = STAGING_SEED, STAGING, STAGING_PEERS
    names = [name for name, _ in services]
    if len(set(names)) != len(names) or any(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) is None for name in names
    ):
        raise ValueError("service names must be distinct path components")
    fresh_directory(output)
    reports = []
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        for index, (name, style) in enumerate(services):
            private = which == "private"
            bank = plugin.BANKS[index % len(plugin.BANKS)] if private else bank1
            strategy = plugin.Strategy if private else Strategy
            spec = draw_spec(rng, bank, name, style, 1 + index % 3, private, peers)
            built = build(spec, strategy(rng, name), rng, Path(scratch) / name)
            if private:
                reports.append(
                    emit(
                        built,
                        output / "tests/private/fleet",
                        output / "tests/private/cases" / f"{name}.json",
                        output / "solution/gold",
                    )
                )
            else:
                write_tree(output / name, built.v2)
                reports.append(built.report)
    if which == "staging":
        save_json(
            output / "limits.json",
            {r["service"]: {"limit": r["limit"], "calls": r["calls"]} for r in reports},
        )
    save_json(report, reports)
    return int(any(r["problems"] for r in reports))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("which", choices=("private", "staging"))
    parser.add_argument("--plugin", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if (args.plugin is None) == (args.which == "private"):
        parser.error(
            "--plugin is required for private generation and forbidden for staging"
        )
    return generate(args.which, args.output, args.report, args.plugin)


if __name__ == "__main__":
    raise SystemExit(main())

"""Replay recorded traffic against one service in the staging cell and print what it did.

    python3 cellrun.py SERVICE_DIR TRAFFIC_JSON [ID ...]

TRAFFIC_JSON holds {"scenarios": [...]}; with IDs, only those scenarios run. Each scenario starts a
fresh platform (clock, records, scripted faults) and a freshly imported service, then runs its
steps: handler calls, event deliveries, job runs and clock advances. The output is one JSON object
per line: {"id": ..., "observed": {...}} with the requested observations:

    result      the outcome of each step (status and body; a list per delivery)
    calls       every platform request, in order
    events      every published event, with topic and envelope
    store:NAME  the platform's records of one collection at the end
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tomllib


def service_entry(service_dir: str) -> tuple[str, str]:
    with open(os.path.join(service_dir, "pyproject.toml"), "rb") as handle:
        entry = tomllib.load(handle)["tool"]["wharfline"]["service"]
    module, _, attr = entry.partition(":")
    return module, attr or "SERVICE"


def fresh_service(module: str, attr: str):
    package = module.split(".")[0]
    for name in list(sys.modules):
        if name == package or name.startswith(package + "."):
            del sys.modules[name]
    return getattr(importlib.import_module(module), attr).start()


def outcome(response) -> dict:
    return {"status": response.status, "body": response.body}


def run(scenario: dict, module: str, attr: str) -> dict:
    from wharfline import testing

    platform = testing.Platform(
        now=scenario.get("now", "2026-03-07T12:00:00Z"),
        data=scenario.get("data"),
        faults=scenario.get("faults"),
    )
    results = []
    with testing.installed(platform):
        service = fresh_service(module, attr)
        for step in scenario["steps"]:
            op = step["op"]
            if op == "call":
                results.append(
                    outcome(testing.call(service, step["name"], **step.get("args", {})))
                )
            elif op == "job":
                results.append(
                    outcome(
                        testing.run_job(service, step["name"], **step.get("args", {}))
                    )
                )
            elif op == "deliver":
                outcomes = testing.deliver(
                    service, step["topic"], step["event"], crash=step.get("crash")
                )
                results.append([outcome(r) for r in outcomes])
            elif op == "advance":
                platform.advance(step["seconds"])
            else:
                raise ValueError(f"unknown step {op}")
    observed = {}
    for key in scenario["observe"]:
        if key == "result":
            observed[key] = results
        elif key == "calls":
            observed[key] = platform.calls
        elif key == "events":
            observed[key] = platform.events
        elif key.startswith("store:"):
            observed[key] = platform.snapshot(key.split(":", 1)[1])
    return json.loads(json.dumps(observed, sort_keys=True, default=str))


def main(argv: list[str]) -> int:
    service_dir, traffic = argv[1], argv[2]
    wanted = set(argv[3:])
    sys.path.insert(0, os.path.abspath(service_dir))
    module, attr = service_entry(service_dir)
    with open(traffic, encoding="utf-8") as handle:
        scenarios = json.load(handle)["scenarios"]
    for scenario in scenarios:
        if wanted and scenario["id"] not in wanted:
            continue
        try:
            observed = run(scenario, module, attr)
        except Exception as exc:  # noqa: BLE001 - recorded as the outcome
            observed = {"error": type(exc).__name__}
        print(
            json.dumps({"id": scenario["id"], "observed": observed}, sort_keys=True),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

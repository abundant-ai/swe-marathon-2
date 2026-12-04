"""Replay recorded traffic against one service in the grading image and print what it did.

    python3 cellrun.py [--fd N] SERVICE_DIR TRAFFIC_JSON [ID ...]

TRAFFIC_JSON holds {"scenarios": [...]}; with IDs, only those scenarios run. Each scenario starts a
fresh platform (clock, records, scripted faults) and a freshly imported service, then runs its
steps: handler calls, event deliveries, job runs and clock advances. The output is one JSON object
per line: {"id": ..., "observed": {...}} with the requested observations:

    result      the outcome of each step (status and body; a list per delivery)
    calls       every platform request, in order
    events      every published event, with topic and envelope
    store:NAME  the platform's records of one collection at the end

With --fd N, the first line of standard input is a token that every output line carries, and the
lines go to file descriptor N instead of standard output, so what the service prints is not taken
for a result.

wharfline itself must come through every scenario unchanged: its modules are loaded from where
wharfline is installed, and the names their modules and classes define still refer to the same
objects. A scenario after which that no longer holds is reported as {"error": "IntegrityError"}.
"""

from __future__ import annotations

import importlib
import json
import os
import pkgutil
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


def snapshot() -> dict:
    """What wharfline's loaded modules and their classes bind, by identity."""
    state = {}
    for name, module in sorted(sys.modules.items()):
        if name != "wharfline" and not name.startswith("wharfline."):
            continue
        names = vars(module)
        state[name] = (
            getattr(module, "__file__", None),
            {key: id(value) for key, value in names.items()},
        )
        for key, value in names.items():
            if isinstance(value, type) and value.__module__ == name:
                state[f"{name}:{key}"] = (
                    None,
                    {k: id(v) for k, v in vars(value).items()},
                )
    return state


def intact(before: dict, home: str) -> bool:
    after = snapshot()
    for name, (path, names) in before.items():
        if after.get(name) != (path, names):
            return False
    for name, (path, _names) in after.items():
        if (
            name not in before
            and ":" not in name
            and (not path or not os.path.realpath(path).startswith(home + os.sep))
        ):
            return False
    return True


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
    args = argv[1:]
    fd = None
    if args[:1] == ["--fd"]:
        fd, args = int(args[1]), args[2:]
    service_dir, traffic = args[0], args[1]
    wanted = set(args[2:])
    token = None
    out = sys.stdout
    if fd is not None:
        token = sys.stdin.readline().strip()
        sys.stdin.close()
        out = os.fdopen(fd, "w", encoding="utf-8")
    with open(traffic, encoding="utf-8") as handle:
        scenarios = json.load(handle)["scenarios"]
    import wharfline

    for found in pkgutil.walk_packages(wharfline.__path__, "wharfline."):
        importlib.import_module(found.name)
    home = os.path.realpath(os.path.dirname(wharfline.__file__))
    before = snapshot()
    # After wharfline is loaded, so the service's own directory comes last on the path.
    sys.path.append(os.path.abspath(service_dir))
    module, attr = service_entry(service_dir)
    for scenario in scenarios:
        if wanted and scenario["id"] not in wanted:
            continue
        try:
            observed = run(scenario, module, attr)
        except Exception as exc:  # noqa: BLE001 - recorded as the outcome
            observed = {"error": type(exc).__name__}
        if not intact(before, home):
            observed = {"error": "IntegrityError"}
        row = {"id": scenario["id"], "observed": observed}
        if token is not None:
            row["token"] = token
        out.write(json.dumps(row, sort_keys=True) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

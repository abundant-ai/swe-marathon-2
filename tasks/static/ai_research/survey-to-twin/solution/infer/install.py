"""python -m infer.install TWIN_DIR MEASURED_JSON

Installs the measured twin: writes TWIN_DIR/_params.json (constants, rules,
hinge side, bookcase shelf rule) and TWIN_DIR/_scene.json (the kitchen items)
from MEASURED_JSON (the output of `python -m infer`), smoke-tests the twin
(`python -m twin describe`, one build per family at mid-range parameters and
the scene build) and prints the provenance of every value: value, spread, n,
kind ("measured" or "trade default") and the photos or clips behind it.

Exit status: 0 when every value is measured cleanly; 1 when any fact is
missing, unresolved or out of its sanity range, or a rule could not be
derived (the twin files are still written so that the gaps can be inspected);
2 when MEASURED_JSON has no parameters or the smoke test fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return f"{v:.5g}"
    if isinstance(v, dict):
        return " ".join(
            f"{k}={x:.3f}" for k, x in v.items() if isinstance(x, (int, float))
        )
    return str(v)


def print_provenance(rows: list[dict], out=sys.stdout) -> None:
    cur = None
    for r in rows:
        if r["what"] != cur:
            cur = r["what"]
            print(f"\n== {cur}", file=out)
            print(
                f"{'name':28s} {'value':>12s} {'spread':>9s} {'n':>3s}  kind / sources",
                file=out,
            )
        print(
            f"{str(r['name'])[:28]:28s} {_fmt(r['value']):>12s} {_fmt(r['spread']):>9s} "
            f"{r['n']:>3}  {r['kind']}  [{r['source_ids']}]",
            file=out,
        )


def smoke_test(twin: Path) -> list[str]:
    """Problems found running the installed twin as a package."""
    errs = []
    cmd = [sys.executable, "-m", twin.name]

    def call(*args):
        return subprocess.run(
            cmd + list(args),
            check=False,
            cwd=twin.parent,
            capture_output=True,
            text=True,
            timeout=120,
        )

    res = call("describe")
    if res.returncode != 0:
        return [f"describe failed: {res.stderr.strip()[-400:]}"]
    desc = json.loads(res.stdout)
    with tempfile.TemporaryDirectory() as tmp:
        for name, fam in desc["families"].items():
            params = {k: (r["min"] + r["max"]) / 2 for k, r in fam["params"].items()}
            pf = Path(tmp) / f"{name}.json"
            pf.write_text(json.dumps(params))
            res = call(
                "family", name, "--params", str(pf), "--out", str(Path(tmp) / name)
            )
            if res.returncode != 0:
                errs.append(f"family {name} failed: {res.stderr.strip()[-400:]}")
        res = call("build", "--out", str(Path(tmp) / "scene"))
        if res.returncode != 0:
            errs.append(f"scene build failed: {res.stderr.strip()[-400:]}")
    return errs


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        return 2
    twin, measured = Path(argv[0]).resolve(), Path(argv[1])
    res = json.loads(measured.read_text())
    if "params" not in res:
        print(
            f"install: {measured} has no twin parameters: {res.get('error', res)}",
            file=sys.stderr,
        )
        return 2
    twin.mkdir(parents=True, exist_ok=True)
    (twin / "_params.json").write_text(
        json.dumps(res["params"], indent=1, sort_keys=True) + "\n"
    )
    (twin / "_scene.json").write_text(json.dumps(res["scene"], indent=1) + "\n")
    print_provenance(res.get("provenance", []))
    errs = smoke_test(twin)
    for e in errs:
        print(f"install: smoke test: {e}", file=sys.stderr)
    problems = res.get("problems", [])
    if problems:
        print(
            f"\ninstall: {len(problems)} values are not cleanly measured:",
            file=sys.stderr,
        )
        for p in problems:
            print(f"  {p}", file=sys.stderr)
    print(f"\ninstall: twin written to {twin}")
    if errs:
        return 2
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

"""Track the best solution across development rounds and promote it to the oracle.

Every scored solution, the reference or a coding agent's, is recorded in
``best/ledger.json`` with its Oddish reward and component scores on the task
version it ran on, and its deliverables are archived under ``best/<id>/app``.
A candidate replaces the oracle in ``solution/app`` only after ``validate``
passes and it beats the current oracle by the promotion margin on the same
task version. The previous oracle stays archived, so every promotion can be
undone.

Commands (run from the task root with the verifier environment's Python):

    record   --trial DIR --id ID --source TEXT   archive a pulled Oddish trial and add it to the ledger
    record   --reference --id ID --trial DIR     the same for an oracle run (archives solution/app)
    validate ID                                   integrity checks and a local numeric regrade
    promote  ID                                   copy the archived solution into solution/app
    status                                        print the ledger, best first per version
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEST = ROOT / "best"
LEDGER = BEST / "ledger.json"
ORACLE = ROOT / "solution" / "app"
PARTS = ("td_learner", "report", "experiments", "dev")
FORMAL = ("Claims.lean", "Claims")
NUMERIC = ("stability", "tabular", "accuracy", "control")
MARGIN = 0.05  # judge noise: the same oracle scored 0.7406 (v8) and 0.8656 (v9); two theory samples now halve that
SALT = 20261206  # fixed, so local regrades of different solutions see the same fresh cases
IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".lake", ".git")


def load() -> dict:
    if LEDGER.is_file():
        return json.loads(LEDGER.read_text())
    return {"oracle": None, "margin": MARGIN, "entries": []}


def save(ledger: dict) -> None:
    BEST.mkdir(exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2) + "\n")


def copy_solution(source: Path, dest: Path) -> None:
    """Copy the deliverable parts of an ``/app`` tree: never ``credit_lab`` or the Lean template."""
    for part in PARTS:
        if (source / part).is_dir():
            shutil.copytree(source / part, dest / part, ignore=IGNORE, dirs_exist_ok=True)
    for name in FORMAL:
        path = source / "formal" / name
        if path.is_file():
            (dest / "formal").mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest / "formal" / name)
        elif path.is_dir():
            shutil.copytree(path, dest / "formal" / name, ignore=IGNORE, dirs_exist_ok=True)


def trial_root(trial: Path) -> Path:
    found = sorted(trial.glob("trials/*/verifier/metrics.json"))
    if not found:
        sys.exit(f"no verifier/metrics.json under {trial}; pull the trial with --structured --files")
    return found[0].parents[1]


def record(args: argparse.Namespace) -> None:
    ledger = load()
    if any(e["id"] == args.id for e in ledger["entries"]):
        sys.exit(f"{args.id} is already in the ledger")
    root = trial_root(args.trial)
    metrics = json.loads((root / "verifier" / "metrics.json").read_text())["metrics"]
    details = json.loads((root / "verifier" / "details.json").read_text())
    source = ORACLE if args.reference else root / "artifacts" / "app"
    if not (source / "td_learner").is_dir():
        sys.exit(f"{source} has no td_learner")
    dest = BEST / args.id / "app"
    if dest.exists():
        shutil.rmtree(dest)
    copy_solution(source, dest)
    contract = details.get("contract", {})
    ledger["entries"].append({
        "id": args.id, "source": args.source, "trial": root.name, "task_version": args.version,
        "recorded": date.today().isoformat(), "reward": metrics.get("reward"),
        "components": {k: metrics.get(k) for k in (*NUMERIC, "theory", "report")},
        "contract_passed": contract.get("unit_tests", {}).get("failure") is None and metrics.get("reward", 0) > 0,
        "validated": args.reference, "local": None,
    })
    if args.reference and ledger["oracle"] is None:
        ledger["oracle"] = args.id
    save(ledger)
    print(f"recorded {args.id}: reward {metrics.get('reward')} on version {args.version}")


def regrade(app: Path) -> dict:
    """Numeric components of a local quick grading (no judges, no Lean), with the fixed salt."""
    with tempfile.TemporaryDirectory() as tmp:
        out, scratch = Path(tmp) / "out", Path(tmp) / "scratch"
        cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(app),
               "--library", str(ROOT / "common"), "--private", str(ROOT / "tests" / "private"),
               "--output", str(out), "--scratch", str(scratch), "--sandbox-user", "", "--salt", str(SALT),
               "--quick", "--no-judges"]
        subprocess.run(cmd, cwd=ROOT / "tests", check=False, stdout=subprocess.DEVNULL)
        metrics = json.loads((out / "metrics.json").read_text())["metrics"]
    return {k: metrics.get(k) for k in ("reward", *NUMERIC)}


def validate(args: argparse.Namespace) -> None:
    """Checks before a solution may become the oracle. Prints every problem; exits 1 if any."""
    ledger = load()
    entry = next((e for e in ledger["entries"] if e["id"] == args.id), None)
    if entry is None:
        sys.exit(f"{args.id} is not in the ledger")
    app = BEST / args.id / "app"
    problems = []
    with tempfile.TemporaryDirectory() as tmp:  # installs the way solve.sh does, then runs its tests
        work = Path(tmp) / "app"
        copy_solution(app, work)
        shutil.copytree(ROOT / "common" / "credit_lab", work / "credit_lab")
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "td_learner"], cwd=work,
                              capture_output=True, text=True, env={"PYTHONPATH": str(work), "PATH": "/usr/bin:/bin"})
        if done.returncode != 0:
            problems.append("its unit tests fail when installed as the oracle: " + done.stdout.strip()[-300:])
    sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]
    from verifier.judging.evidence import is_test_file
    from verifier.runs import source_audit
    hits = [h for h in source_audit(app) if not is_test_file(h["file"])]  # tests may pickle or read files
    if hits:
        problems.append(f"learner source reads files or the environment in {len(hits)} places; review by hand: "
                        + ", ".join(sorted({h['file'] for h in hits})))
    local = regrade(app)
    entry["local"] = local
    oracle = next((e for e in ledger["entries"] if e["id"] == ledger["oracle"]), None)
    if oracle is not None and oracle["id"] != entry["id"]:
        if oracle.get("local") is None:
            oracle["local"] = regrade(BEST / oracle["id"] / "app")
        if (local["reward"] or 0) < (oracle["local"]["reward"] or 0):
            problems.append(f"local numeric reward {local['reward']:.4f} is below the oracle's "
                            f"{oracle['local']['reward']:.4f} on the same fresh cases")
    if not (local["reward"] or 0) > 0:
        problems.append("the local grading does not pass the contract")
    fresh = load()  # the regrade takes an hour; keep entries recorded meanwhile
    for e in fresh["entries"]:
        if e["id"] in (entry["id"], oracle["id"] if oracle else None):
            e.update(entry if e["id"] == entry["id"] else {"local": oracle["local"]})
    entry = next(e for e in fresh["entries"] if e["id"] == args.id)
    entry["validated"] = not problems
    entry["validation_problems"] = problems
    save(fresh)
    print(json.dumps({"id": entry["id"], "local": local, "problems": problems}, indent=2))
    sys.exit(1 if problems else 0)


def promote(args: argparse.Namespace) -> None:
    ledger = load()
    entry = next((e for e in ledger["entries"] if e["id"] == args.id), None)
    oracle = next((e for e in ledger["entries"] if e["id"] == ledger["oracle"]), None)
    if entry is None or not entry.get("validated"):
        sys.exit(f"{args.id} is not validated; run validate first")
    if oracle is not None and not args.force:
        same = entry["task_version"] == oracle["task_version"]
        if not same:
            sys.exit(f"{args.id} ran on version {entry['task_version']} and the oracle on "
                     f"{oracle['task_version']}; rerun the oracle on the same version, or pass --force")
        if entry["reward"] < oracle["reward"] + ledger["margin"]:
            sys.exit(f"{args.id} reward {entry['reward']:.4f} does not beat the oracle's "
                     f"{oracle['reward']:.4f} by the margin {ledger['margin']}")
    for part in PARTS:
        shutil.rmtree(ORACLE / part, ignore_errors=True)
    for name in FORMAL:
        path = ORACLE / "formal" / name
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    copy_solution(BEST / args.id / "app", ORACLE)
    ledger.setdefault("history", []).append({"date": date.today().isoformat(), "from": ledger["oracle"],
                                             "to": args.id})
    ledger["oracle"] = args.id
    save(ledger)
    print(f"solution/app is now {args.id}; the previous oracle stays in best/{oracle['id'] if oracle else '-'}")


def status(_: argparse.Namespace) -> None:
    ledger = load()
    print(f"oracle: {ledger['oracle']}   promotion margin: {ledger['margin']}")
    for e in sorted(ledger["entries"], key=lambda e: (-e["task_version"], -(e["reward"] or 0))):
        local = e.get("local") or {}
        print(f"  v{e['task_version']:<3} {e['reward'] or 0:.4f}  {e['id']:<28} {e['source']:<34} "
              f"validated={e.get('validated')} local={local.get('reward')}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("record")
    r.add_argument("--trial", type=Path, required=True)
    r.add_argument("--id", required=True)
    r.add_argument("--source", required=True)
    r.add_argument("--version", type=int, required=True)
    r.add_argument("--reference", action="store_true", help="the trial ran the oracle in solution/app")
    v = sub.add_parser("validate")
    v.add_argument("id")
    p = sub.add_parser("promote")
    p.add_argument("id")
    p.add_argument("--force", action="store_true", help="skip the same-version reward comparison")
    sub.add_parser("status")
    args = parser.parse_args()
    {"record": record, "validate": validate, "promote": promote, "status": status}[args.command](args)


if __name__ == "__main__":
    main()

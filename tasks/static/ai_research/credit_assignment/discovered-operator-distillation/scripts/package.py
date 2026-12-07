"""Stage the runtime bundle under ``experiment/dist/<task>/``.

Selects files explicitly: the brief, ``task.toml``, the oracle, the agent image
context (``environment/`` plus a copy of ``common/rulelab``), and the verifier
image context (``tests/`` plus the private cases and references, the verifier
dependency files from ``verifier-env/``, the solver lock as ``rule-env/``, and
its own copy of ``rulelab``). The task README, ``checks/``, ``scripts/`` and
``experiment/`` are never included.

    python scripts/package.py            # stage
    python scripts/package.py --verify   # stage, then run the oracle through the bundle's verifier (quick)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = tomllib.loads((ROOT / "task.toml").read_text())["task"]["name"].split("/")[-1]
DIST = ROOT / "experiment" / "dist" / TASK_NAME
DOCKERIGNORE = "**/.git\n**/__pycache__\n**/*.pyc\n"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache")
PRIVATE = ("cases.json", "references.json")
FORBIDDEN = ("checks", "scripts", "experiment", "README.md", "verifier-env")


def check_private(private: Path) -> None:
    """Refuse private inputs without a salt or with a cell that has no calibrated reference.

    Raises:
        ValueError: A problem was found.
    """
    cases = json.loads((private / "cases.json").read_text())
    refs = json.loads((private / "references.json").read_text())["cells"]
    problems = [] if isinstance(cases.get("salt"), int) else ["cases.json has no integer salt"]
    for key, field in (("performance", "best_area"), ("control", "best_return")):
        for cell in cases[key]:
            entry = refs.get(cell["id"], {})
            if field not in entry:
                problems.append(f"no reference for {cell['id']}")
            seeds = entry.get("seed_areas" if key == "performance" else "seed_returns", {})
            if sorted(seeds) != sorted(str(s) for s in cell["seeds"]):
                problems.append(f"reference seeds of {cell['id']} differ from the cell's seeds")
    if problems:
        raise ValueError("private inputs are not ready: " + "; ".join(problems))


def stage(dest: Path) -> list[str]:
    """Write the bundle to ``dest`` and return its relative file list."""
    for name in PRIVATE:
        if not (ROOT / "tests" / "private" / name).is_file():
            raise FileNotFoundError(f"tests/private/{name} is missing; run scripts/make_private.py and "
                                    "scripts/calibrate_references.py first")
    check_private(ROOT / "tests" / "private")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in ("task.toml", "instruction.md"):
        shutil.copy2(ROOT / name, dest / name)
    shutil.copytree(ROOT / "solution", dest / "solution", ignore=IGNORE)
    env = dest / "environment"
    env.mkdir()
    for name in ("Dockerfile", "pyproject.toml", "uv.lock"):
        shutil.copy2(ROOT / "environment" / name, env / name)
    shutil.copytree(ROOT / "common" / "rulelab", env / "rulelab", ignore=IGNORE)
    (env / ".dockerignore").write_text(DOCKERIGNORE)
    tests = dest / "tests"
    tests.mkdir()
    for name in ("Dockerfile", "test.sh", "verify.py"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    shutil.copytree(ROOT / "tests" / "verifier", tests / "verifier", ignore=IGNORE)
    (tests / "private").mkdir()
    for name in PRIVATE:
        shutil.copy2(ROOT / "tests" / "private" / name, tests / "private" / name)
    for folder, source in (("runtime", "verifier-env"), ("rule-env", "environment")):
        (tests / folder).mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy2(ROOT / source / name, tests / folder / name)
    shutil.copytree(ROOT / "common" / "rulelab", tests / "rulelab", ignore=IGNORE)
    (tests / ".dockerignore").write_text(DOCKERIGNORE)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    leaked = [f for f in files if Path(f).parts[0] in FORBIDDEN]
    if leaked:
        raise RuntimeError(f"development files in bundle: {leaked}")
    manifest = {f: hashlib.sha256((dest / f).read_bytes()).hexdigest() for f in files}
    (dest.parent / f"{TASK_NAME}.manifest.json").write_text(json.dumps(manifest, indent=1))
    return files


def verify_bundle(dest: Path) -> int:
    """Grade the bundle's oracle with only the bundle's verifier and library (quick, no judges, one worker)."""
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(dest / "solution" / "app", app)
        out = Path(tmp) / "out"
        cmd = [sys.executable, "-I", "-B", str(dest / "tests" / "verify.py"), "--app", str(app),
               "--library", str(dest / "tests"), "--worker", str(dest / "tests" / "verifier" / "worker.py"),
               "--rule-python", sys.executable, "--private", str(dest / "tests" / "private"),
               "--scratch", str(Path(tmp) / "scratch"), "--output", str(out), "--sandbox-user", "",
               "--quick", "--no-judges", "--workers", "1"]
        status = subprocess.run(cmd, cwd=tmp, check=False).returncode
        print(f"bundle verify exit {status}; reward files: {sorted(p.name for p in out.glob('reward*'))}")
        return status


def main() -> int:
    """Stage the bundle and optionally check it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    files = stage(DIST)
    print(f"staged {len(files)} files in {DIST}")
    return verify_bundle(DIST) if args.verify else 0


if __name__ == "__main__":
    raise SystemExit(main())

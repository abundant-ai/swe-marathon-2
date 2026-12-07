"""Stage the runtime bundle under ``experiment/dist/<task>/``.

Selects files explicitly: the brief, ``task.toml``, the oracle, the agent image
context (``environment/`` plus a copy of ``common/credit_lab``), and the
verifier image context (``tests/`` plus the private cases and references, the
verifier dependency files from ``verifier-env/`` as ``runtime/``, the agent's
dependency files as ``agent-env/``, and a copy of ``credit_lab``). The task
README, ``checks/``, ``scripts/``, and ``experiment/`` are never included.

    python scripts/package.py            # stage
    python scripts/package.py --verify   # stage, then run the bundle's verifier on the oracle (no judges)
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
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache", ".ruff_cache", "*.part.md")
PRIVATE = ("cases.json", "references.json")
FORBIDDEN = ("checks", "scripts", "experiment", "README.md", "verifier-env", "common")


def check_private(private: Path) -> dict:
    """Refuse private data that is missing, unsalted, or lacks a reference for a scored case."""
    cases = json.loads((private / "cases.json").read_text())
    references = json.loads((private / "references.json").read_text())
    problems = []
    if not isinstance(cases.get("salt"), int) or references.get("salt") != cases["salt"]:
        problems.append("cases.json and references.json must share one integer salt")
    problems += [f"no tabular reference for {c['name']}" for c in cases["tabular"]
                 if c["name"] not in references.get("tabular", {})]
    problems += [f"no deep reference for {c['name']}" for g in ("standard", "delay") for c in cases["deep"][g]
                 if c["name"] not in references.get("deep", {})]
    if problems:
        raise ValueError("private data not ready: " + "; ".join(problems))
    return cases


def stage(dest: Path) -> list[str]:
    """Write the bundle to ``dest`` and return its relative file list."""
    cases = check_private(ROOT / "tests" / "private")
    if cases["profile"] != "full":
        print(f"warning: staging the {cases['profile']!r} profile; graded runs need the full profile",
              file=sys.stderr)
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
    shutil.copytree(ROOT / "common" / "credit_lab", env / "credit_lab", ignore=IGNORE)
    (env / ".dockerignore").write_text(DOCKERIGNORE)
    tests = dest / "tests"
    tests.mkdir()
    for name in ("Dockerfile", "test.sh", "verify.py"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    shutil.copytree(ROOT / "tests" / "verifier", tests / "verifier", ignore=IGNORE)
    (tests / "private").mkdir()
    for name in PRIVATE:
        shutil.copy2(ROOT / "tests" / "private" / name, tests / "private" / name)
    for source, target in (("verifier-env", "runtime"), ("environment", "agent-env")):
        (tests / target).mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy2(ROOT / source / name, tests / target / name)
    shutil.copytree(ROOT / "common" / "credit_lab", tests / "credit_lab", ignore=IGNORE)
    (tests / ".dockerignore").write_text(DOCKERIGNORE)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    leaked = [f for f in files if Path(f).parts[0] in FORBIDDEN]
    if leaked:
        raise RuntimeError(f"development files in bundle: {leaked}")
    manifest = {f: hashlib.sha256((dest / f).read_bytes()).hexdigest() for f in files}
    (dest.parent / f"{TASK_NAME}.manifest.json").write_text(json.dumps(manifest, indent=1))
    return files


def verify_bundle(dest: Path, app: Path) -> int:
    """Run the bundle's verifier on ``app`` as the current user, without judges."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        cmd = [sys.executable, "-I", "-B", str(dest / "tests" / "verify.py"), "--library", str(dest / "tests"),
               "--private", str(dest / "tests" / "private"), "--scratch", str(Path(tmp) / "scratch"),
               "--sandbox-user", "", "--runtime-python", sys.executable, "--app", str(app), "--output", str(out),
               "--no-judges"]
        status = subprocess.run(cmd, cwd=tmp, check=False).returncode
        print(f"bundle verify exit {status}; reward files: {sorted(p.name for p in out.glob('reward*'))}")
        return status


def main() -> int:
    """Stage the bundle and optionally check it."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    files = stage(DIST)
    print(f"staged {len(files)} files in {DIST}")
    return verify_bundle(DIST, DIST / "solution" / "app") if args.verify else 0


if __name__ == "__main__":
    raise SystemExit(main())

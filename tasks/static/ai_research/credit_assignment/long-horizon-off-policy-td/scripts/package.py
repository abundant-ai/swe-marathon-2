"""Stage the runtime bundle under ``experiment/dist/<task>/``.

Selects files explicitly: the brief, ``task.toml``, the agent image context
(``environment/`` plus a copy of ``common/credit_lab``), and the verifier
image context (``tests/`` plus the private ladder, the reference results, the
verifier dependency files from ``verifier-env/``, and its own copy of
``credit_lab``). The task
README, ``checks/``, ``scripts/``, and ``experiment/`` are never included.

    python scripts/package.py            # stage
    python scripts/package.py --verify   # stage, then grade a fixture from the bundle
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
DIST = ROOT / "experiment" / "dist" / TASK_NAME  # Oddish requires the directory to match the task name
DOCKERIGNORE = "**/.git\n**/__pycache__\n**/*.pyc\n"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache", ".ruff_cache")
PRIVATE = ("ladder.json", "reference_results.json")
FORBIDDEN = ("checks", "scripts", "experiment", "README.md", "verifier-env")


def stage(dest: Path) -> list[str]:
    """Write the bundle to ``dest`` and return its relative file list.

    Raises:
        FileNotFoundError: A private input has not been generated.
    """
    for name in PRIVATE:
        if not (ROOT / "tests" / "private" / name).is_file():
            raise FileNotFoundError(f"tests/private/{name} is missing; run scripts/make_ladder.py and "
                                    "scripts/calibrate_references.py first")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in ("task.toml", "instruction.md"):
        shutil.copy2(ROOT / name, dest / name)
    shutil.copytree(ROOT / "solution", dest / "solution", ignore=IGNORE)  # oracle only; never in the agent image
    env = dest / "environment"
    env.mkdir()
    for name in ("Dockerfile", "pyproject.toml", "uv.lock"):
        shutil.copy2(ROOT / "environment" / name, env / name)
    shutil.copytree(ROOT / "common" / "credit_lab", env / "credit_lab", ignore=IGNORE)
    shutil.copytree(ROOT / "common" / "formal", env / "formal", ignore=IGNORE)
    (env / ".dockerignore").write_text(DOCKERIGNORE)
    tests = dest / "tests"
    tests.mkdir()
    for name in ("Dockerfile", "test.sh", "verify.py"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    shutil.copytree(ROOT / "tests" / "verifier", tests / "verifier", ignore=IGNORE)
    (tests / "private").mkdir()
    for name in PRIVATE:
        shutil.copy2(ROOT / "tests" / "private" / name, tests / "private" / name)
    (tests / "runtime").mkdir()
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(ROOT / "verifier-env" / name, tests / "runtime" / name)
    (tests / "learner-env").mkdir()
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(ROOT / "environment" / name, tests / "learner-env" / name)
    shutil.copytree(ROOT / "common" / "credit_lab", tests / "credit_lab", ignore=IGNORE)
    shutil.copytree(ROOT / "common" / "formal", tests / "formal", ignore=IGNORE)
    (tests / ".dockerignore").write_text(DOCKERIGNORE)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    leaked = [f for f in files if Path(f).parts[0] in FORBIDDEN]
    if leaked:
        raise RuntimeError(f"development files in bundle: {leaked}")
    manifest = {f: hashlib.sha256((dest / f).read_bytes()).hexdigest() for f in files}
    (dest.parent / f"{TASK_NAME}.manifest.json").write_text(json.dumps(manifest, indent=1))
    return files


def verify_bundle(dest: Path, fixture: str) -> int:
    """Grade a fixture submission (or ``oracle``: the bundle's solution) with only the bundle's verifier and library."""
    app = dest / "solution" / "app" if fixture == "oracle" else ROOT / "checks" / "fixtures" / fixture
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        cmd = [sys.executable, "-I", "-B", str(dest / "tests" / "verify.py"), "--app",
               str(app), "--library", str(dest / "tests"),
               "--private", str(dest / "tests" / "private"), "--output", str(out),
               "--scratch", str(Path(tmp) / "scratch"), "--sandbox-user", "", "--quick", "--no-judges", "--salt", "1"]
        status = subprocess.run(cmd, cwd=tmp, check=False).returncode
        print(f"bundle verify exit {status}; reward files: {sorted(p.name for p in out.glob('reward*'))}")
        return status


def main() -> int:
    """Stage the bundle and optionally check it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--fixture", default="retrace")
    args = parser.parse_args()
    files = stage(DIST)
    print(f"staged {len(files)} files in {DIST}")
    return verify_bundle(DIST, args.fixture) if args.verify else 0


if __name__ == "__main__":
    raise SystemExit(main())

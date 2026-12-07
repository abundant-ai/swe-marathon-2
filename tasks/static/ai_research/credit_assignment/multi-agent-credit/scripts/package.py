"""Stage the runtime bundle under ``experiment/dist/<task>/``.

Selects files explicitly: the brief, ``task.toml``, the oracle, the agent
image context (``environment/`` plus a copy of ``common/coop_lab``), and the
verifier image context (``tests/`` plus the private cases and reference
results, the verifier and learner dependency files, and its own copy of
``coop_lab``). The task README, ``checks/``, ``scripts/``, and
``experiment/`` never enter the bundle.

    python scripts/package.py                      # stage
    python scripts/package.py --verify oracle      # stage, then run the bundle's verifier on the oracle
    python scripts/package.py --verify nop         # ... or on a fixture from checks/fixtures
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
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache")
DOCKERIGNORE = "**/__pycache__\n**/*.pyc\n"
PRIVATE = ("ladder.json", "reference_results.json")
FORBIDDEN = ("checks", "scripts", "experiment", "README.md", "verifier-env", "common")


def stage(dest: Path) -> list[str]:
    """Write the bundle to ``dest`` and return its files.

    Raises:
        FileNotFoundError: The private cases or reference results have not been generated.
        RuntimeError: A development file ended up in the bundle.
    """
    for name in PRIVATE:
        if not (ROOT / "tests" / "private" / name).is_file():
            raise FileNotFoundError(f"tests/private/{name} is missing; run scripts/make_ladder.py and "
                                    "scripts/calibrate_references.py")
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
    shutil.copytree(ROOT / "common" / "coop_lab", env / "coop_lab", ignore=IGNORE)
    (env / ".dockerignore").write_text(DOCKERIGNORE)
    tests = dest / "tests"
    tests.mkdir()
    for name in ("Dockerfile", "test.sh", "verify.py"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    shutil.copytree(ROOT / "tests" / "verifier", tests / "verifier", ignore=IGNORE)
    (tests / "private").mkdir()
    for name in PRIVATE:
        shutil.copy2(ROOT / "tests" / "private" / name, tests / "private" / name)
    for folder, source in (("runtime", "verifier-env"), ("learner-env", "environment")):
        (tests / folder).mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy2(ROOT / source / name, tests / folder / name)
    shutil.copytree(ROOT / "common" / "coop_lab", tests / "coop_lab", ignore=IGNORE)
    (tests / ".dockerignore").write_text(DOCKERIGNORE)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    leaked = [f for f in files if Path(f).parts[0] in FORBIDDEN]
    if leaked:
        raise RuntimeError(f"development files in bundle: {leaked}")
    manifest = {f: hashlib.sha256((dest / f).read_bytes()).hexdigest() for f in files}
    (dest.parent / f"{TASK_NAME}.manifest.json").write_text(json.dumps(manifest, indent=1))
    return files


def verify_bundle(dest: Path, fixture: str, only: str) -> int:
    """Run the bundle's verifier, without judges or sandbox users, on the oracle or a fixture."""
    app = dest / "solution" / "app" if fixture == "oracle" else ROOT / "checks" / "fixtures" / fixture
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        cmd = [sys.executable, "-I", "-B", str(dest / "tests" / "verify.py"), "--app", str(app),
               "--library", str(dest / "tests"), "--worker", str(dest / "tests" / "verifier" / "worker.py"),
               "--private", str(dest / "tests" / "private"), "--scratch", str(Path(tmp) / "scratch"),
               "--output", str(out), "--learner-python", sys.executable, "--workers", "1", "--no-judges"]
        if only:
            cmd += ["--only", only]
        status = subprocess.run(cmd, cwd=tmp, check=False).returncode
        print(f"bundle verify exit {status}; reward files: {sorted(p.name for p in out.glob('reward*'))}")
        return status


def main() -> int:
    """Stage the bundle and optionally run its verifier."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", default="", help="oracle or a fixture name")
    parser.add_argument("--only", default="", help="case groups to keep when verifying")
    args = parser.parse_args()
    files = stage(DIST)
    print(f"staged {len(files)} files in {DIST}")
    return verify_bundle(DIST, args.verify, args.only) if args.verify else 0


if __name__ == "__main__":
    raise SystemExit(main())

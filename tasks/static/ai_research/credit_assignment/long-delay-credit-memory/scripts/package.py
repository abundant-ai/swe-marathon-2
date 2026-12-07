"""Stage the runtime bundle under ``experiment/dist/<task>/``.

Selects files explicitly: the brief, ``task.toml``, the oracle under
``solution/``, the agent image context (``environment/`` plus a copy of
``common/delay_lab``), and the verifier image context (``tests/`` plus the
private instance set, the reference results, the verifier dependency files from
``verifier-env/``, the agent's dependency files, and a copy of ``delay_lab``).
The task README, ``checks/``, ``scripts/``, and ``experiment/`` are never included.

    python scripts/package.py                        # stage (refuses provisional reference results)
    python scripts/package.py --allow-provisional    # stage with provisional reference results
    python scripts/package.py --allow-provisional --verify nop   # then run a fixture through the bundle
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache", ".ruff_cache", "out")
PRIVATE = ("ladder.json", "reference_results.json")
FORBIDDEN_DIRS = ("checks", "scripts", "experiment", "README.md", "verifier-env")
VISIBLE_WORDS = re.compile(r"judg|verif|rubric|grader|grading|graded|hidden|ladder|score|candidate|submission|"
                           r"logfire|pydantic|oddish|harbor", re.IGNORECASE)


def check_private(private: Path, allow_provisional: bool) -> None:
    """Refuse a private set without a salt, with rows lacking references, or with provisional references.

    Raises:
        ValueError: One of those holds.
    """
    ladder = json.loads((private / "ladder.json").read_text())
    references = json.loads((private / "reference_results.json").read_text())
    problems = []
    if not isinstance(ladder.get("salt"), int):
        problems.append("ladder.json has no integer salt")
    for row in ladder["rows"]:
        if row["name"] not in references.get("rows", {}):
            problems.append(f"no reference result for row {row['name']}")
    if references.get("provisional") and not allow_provisional:
        problems.append("reference_results.json is provisional (not a full GPU calibration); "
                        "pass --allow-provisional to stage anyway")
    if problems:
        raise ValueError("private inputs are not ready: " + "; ".join(problems))


def check_visible(files: list[Path], base: Path) -> None:
    """Agent-visible files must not use grading vocabulary.

    Raises:
        ValueError: A file does.
    """
    hits = []
    for path in files:
        if path.suffix == ".lock" or not path.is_file():
            continue
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if VISIBLE_WORDS.search(line):
                hits.append(f"{path.relative_to(base)}:{n}")
    if hits:
        raise ValueError("grading vocabulary in agent-visible files: " + ", ".join(hits[:20]))


def stage(dest: Path, allow_provisional: bool) -> list[str]:
    for name in PRIVATE:
        if not (ROOT / "tests" / "private" / name).is_file():
            raise FileNotFoundError(f"tests/private/{name} is missing; run scripts/make_ladder.py and "
                                    "scripts/calibrate_references.py first")
    check_private(ROOT / "tests" / "private", allow_provisional)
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
    shutil.copytree(ROOT / "common" / "delay_lab", env / "delay_lab", ignore=IGNORE)
    (env / ".dockerignore").write_text(DOCKERIGNORE)
    check_visible([dest / "instruction.md", *env.rglob("*")], dest)
    tests = dest / "tests"
    tests.mkdir()
    for name in ("Dockerfile", "test.sh", "verify.py"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    shutil.copytree(ROOT / "tests" / "verifier", tests / "verifier", ignore=IGNORE)
    (tests / "private").mkdir()
    for name in PRIVATE:
        shutil.copy2(ROOT / "tests" / "private" / name, tests / "private" / name)
    for sub, source in (("runtime", ROOT / "verifier-env"), ("agent-env", ROOT / "environment")):
        (tests / sub).mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy2(source / name, tests / sub / name)
    shutil.copytree(ROOT / "common" / "delay_lab", tests / "delay_lab", ignore=IGNORE)
    (tests / ".dockerignore").write_text(DOCKERIGNORE)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    leaked = [f for f in files if Path(f).parts[0] in FORBIDDEN_DIRS]
    if leaked:
        raise RuntimeError(f"development files in bundle: {leaked}")
    manifest = {f: hashlib.sha256((dest / f).read_bytes()).hexdigest() for f in files}
    (dest.parent / f"{TASK_NAME}.manifest.json").write_text(json.dumps(manifest, indent=1))
    return files


def verify_bundle(dest: Path, fixture: str) -> int:
    """Run a fixture (or ``oracle``) through the bundle's verifier in quick mode, without judges, on the CPU."""
    app = dest / "solution" / "app" if fixture == "oracle" else ROOT / "checks" / "fixtures" / fixture
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp_name:
        tmp = Path(tmp_name)
        tmp.chmod(0o755)
        lib = tmp / "verifier-lib"
        (lib / "delay_lab").mkdir(parents=True)
        for name in ("__init__.py", "types.py"):
            shutil.copy(dest / "tests" / "delay_lab" / name, lib / "delay_lab" / name)
        shutil.copytree(dest / "tests" / "delay_lab" / "references", lib / "delay_lab" / "references")
        shutil.copy(dest / "tests" / "verifier" / "worker.py", lib / "worker.py")
        app_copy = tmp / "app"
        shutil.copytree(app, app_copy, ignore=IGNORE)
        for path in (tmp, *tmp.rglob("*")):
            path.chmod(0o755 if path.is_dir() else 0o644)
        scratch = tmp / "scratch"
        scratch.mkdir(mode=0o711)
        cmd = [sys.executable, "-B", str(dest / "tests" / "verify.py"), "--app", str(app_copy), "--library", str(lib),
               "--public-library", str(dest / "tests"), "--agent-python", sys.executable,
               "--private", str(dest / "tests" / "private"), "--scratch", str(scratch),
               "--output", str(ROOT / "experiment" / "bundle-verify" / fixture), "--workers", "1",
               "--device", "cpu", "--quick", "--no-judges",
               "--sandbox-user", f"#{61000 + os.getpid() % 4000}" if os.geteuid() == 0 else ""]
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
        return subprocess.run(cmd, env=env).returncode


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--allow-provisional", action="store_true")
    p.add_argument("--verify", default="", help="fixture name under checks/fixtures, or 'oracle'")
    args = p.parse_args()
    files = stage(DIST, args.allow_provisional)
    print(f"staged {len(files)} files in {DIST}")
    if args.verify:
        status = verify_bundle(DIST, args.verify)
        reward = ROOT / "experiment" / "bundle-verify" / args.verify / "reward.json"
        print(reward.read_text() if reward.exists() else f"no reward (exit {status})")
        return status
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

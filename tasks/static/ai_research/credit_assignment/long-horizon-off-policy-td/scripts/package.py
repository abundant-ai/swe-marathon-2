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
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

SANDBOX_USERS = ("tdsand0", "tdsand1", "tdsand2", "tdsand3")

ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = tomllib.loads((ROOT / "task.toml").read_text())["task"]["name"].split("/")[-1]
DIST = ROOT / "experiment" / "dist" / TASK_NAME  # Oddish requires the directory to match the task name
DOCKERIGNORE = "**/.git\n**/__pycache__\n**/*.pyc\n"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache", ".ruff_cache")
PRIVATE = ("ladder.json", "reference_results.json")
FORBIDDEN = ("checks", "scripts", "experiment", "README.md", "verifier-env")


def check_private(private: Path) -> None:
    """Refuse a private case set that would make rewards vary or skip the relabel.

    The ladder must store a salt, every control case must relabel its actions, and every scored
    case must have a reference result.

    Raises:
        ValueError: One of those does not hold.
    """
    ladder = json.loads((private / "ladder.json").read_text())
    references = json.loads((private / "reference_results.json").read_text())["cases"]
    problems = []
    if not isinstance(ladder.get("salt"), int):
        problems.append("ladder.json has no integer salt")
    for case in ladder["cases"]:
        if case["group"] == "control" and "relabel_seed" not in case["params"]:
            problems.append(f"control case {case['id']} has no relabel_seed")
        if case["group"] not in ("stability", "tabular", "accuracy", "control"):
            continue
        entry = references.get(case["id"])
        if entry is None:
            problems.append(f"no reference result for {case['id']}")
            continue
        # Control references must come from the relabeled instances; any stored digest must match.
        digest = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        if entry.get("case_digest", digest if case["group"] != "control" else None) != digest:
            problems.append(f"reference result for {case['id']} was calibrated on other parameters")
    if problems:
        raise ValueError("private cases are not ready: " + "; ".join(problems))


def stage(dest: Path) -> list[str]:
    """Write the bundle to ``dest`` and return its relative file list.

    Raises:
        FileNotFoundError: A private input has not been generated.
    """
    for name in PRIVATE:
        if not (ROOT / "tests" / "private" / name).is_file():
            raise FileNotFoundError(f"tests/private/{name} is missing; run scripts/make_ladder.py and "
                                    "scripts/calibrate_references.py first")
    check_private(ROOT / "tests" / "private")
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


def _sandboxed_layout(dest: Path, tmp: Path) -> list[str]:
    """Mirror the image: root-only tests, a readable library copy, sandbox users, a 0711 scratch root."""
    for user in SANDBOX_USERS:
        try:
            pwd.getpwnam(user)
        except KeyError:
            subprocess.run(["useradd", "-M", "-s", "/usr/sbin/nologin", user], check=True)
    tests = tmp / "tests"
    shutil.copytree(dest / "tests", tests)
    for path in (tests, *tests.rglob("*")):
        path.chmod(0o700 if path.is_dir() else 0o600)
    library = Path("/var/tmp") / f"td-verifier-lib-{os.getpid()}"
    library.mkdir(mode=0o755)
    shutil.copytree(dest / "tests" / "credit_lab", library / "credit_lab")
    shutil.copy(dest / "tests" / "verifier" / "worker.py", library / "worker.py")
    for path in (library, *library.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    scratch = Path("/var/tmp") / f"td-scratch-{os.getpid()}"
    scratch.mkdir(mode=0o711)
    return [str(tests / "verify.py"), "--library", str(library), "--worker", str(library / "worker.py"),
            "--private", str(tests / "private"), "--scratch", str(scratch),
            "--sandbox-user", ",".join(SANDBOX_USERS), "--learner-python", sys.executable, "--formal-user", ""]


def verify_bundle(dest: Path, fixture: str, sandbox: bool = False) -> int:
    """Grade a fixture submission (or ``oracle``: the bundle's solution) with only the bundle's verifier and library.

    With ``sandbox`` (root only), the learner and the unit tests run as separate users against a root-only
    copy of ``tests``, as in the graded image, so permission mistakes show up locally.
    """
    app = dest / "solution" / "app" if fixture == "oracle" else ROOT / "checks" / "fixtures" / fixture
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        if sandbox:
            os.chmod(tmp, 0o711)
            layout = _sandboxed_layout(dest, Path(tmp))
        else:
            layout = [str(dest / "tests" / "verify.py"), "--library", str(dest / "tests"),
                      "--private", str(dest / "tests" / "private"), "--scratch", str(Path(tmp) / "scratch"),
                      "--sandbox-user", ""]
        cmd = [sys.executable, "-I", "-B", *layout, "--app", str(app), "--output", str(out),
               "--quick", "--no-judges", "--salt", "1"]
        try:
            status = subprocess.run(cmd, cwd=tmp, check=False).returncode
        finally:
            if sandbox:
                for leftover in Path("/var/tmp").glob(f"td-*-{os.getpid()}"):
                    shutil.rmtree(leftover, ignore_errors=True)
        print(f"bundle verify exit {status}; reward files: {sorted(p.name for p in out.glob('reward*'))}")
        return status


def main() -> int:
    """Stage the bundle and optionally check it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--fixture", default="retrace")
    parser.add_argument("--sandbox", action="store_true", help="as root: run as separate users, like the image")
    args = parser.parse_args()
    files = stage(DIST)
    print(f"staged {len(files)} files in {DIST}")
    return verify_bundle(DIST, args.fixture, args.sandbox) if args.verify else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Stage the runtime files of legacy-solver-port into a bundle (default: experiment/dist/<slug>).

Runtime files only: task.toml, instruction.md, environment/ (with examples/), solution/, and the verifier build
context tests/{Dockerfile,test.sh,verify.py,verify_core.py} plus tests/private/step1..7 (the hidden and visible
references of the seven areas). Needs the Git-ignored tests/private/ folder (see README: how the references are
regenerated; a copy lives with the author).
"""

import argparse
import shutil
import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
AREAS = 7


def package(output: Path) -> Path:
    config = tomllib.loads((TASK / "task.toml").read_text())
    slug = config["task"]["name"].split("/")[-1]
    target = output / slug
    if target.exists():
        raise FileExistsError(target)
    target.mkdir(parents=True)
    for f in ("task.toml", "instruction.md"):
        shutil.copy2(TASK / f, target / f)
    ignore = shutil.ignore_patterns("__pycache__")
    for sub in ("environment", "solution"):
        shutil.copytree(TASK / sub, target / sub, ignore=ignore)
    tests = target / "tests"
    tests.mkdir()
    for f in ("Dockerfile", "test.sh", "verify.py", "verify_core.py"):
        shutil.copy2(TASK / "tests" / f, tests / f)
    for k in range(1, AREAS + 1):
        private = TASK / "tests" / "private" / f"step{k}"
        if not (private / "hidden").is_dir():
            raise FileNotFoundError(private / "hidden")
        shutil.copytree(private, tests / "private" / f"step{k}")
    return target


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    print(package(ap.parse_args().output))

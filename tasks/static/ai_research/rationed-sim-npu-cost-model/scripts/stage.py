"""Stage the private material into the task's Git-ignored paths before packaging.

Usage: python3 scripts/stage.py PRIVATE_DIR

PRIVATE_DIR is the task's private workspace (kept outside this repository). It must hold
src/archsim.cc, out/machine_params.h, out/marks.h, out/marks.json,
out/hidden/{cases.jsonl,truth.json} and out/kit/*.json. Writes:
- environment/archsim-src/{archsim.cc,machine_params.h,marks.h}   (the service build's source,
                                                       values and marks)
- environment/kit/kernels/*.json                       (the visible measurement kit)
- tests/private/{cases.jsonl,truth.json,marks.json}    (the private set)
- tests/private/model/                                 (model source for recording the counts)
- tests/wr2kit/                                        (the visible toolkit, for the checking image)
- solution/model/, solution/marks.json                 (the reference build)
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(
            src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
        )
    else:
        shutil.copyfile(src, dst)


def main(priv: Path) -> int:
    out = priv / "out"
    env = TASK / "environment"
    if not (priv / "src" / "archsim.cc").exists():
        raise SystemExit(f"missing {priv / 'src' / 'archsim.cc'}")
    for need in (
        "machine_params.h",
        "marks.h",
        "marks.json",
        "hidden/cases.jsonl",
        "hidden/truth.json",
    ):
        if not (out / need).exists():
            raise SystemExit(f"missing {out / need}")
    copy(priv / "src" / "archsim.cc", env / "archsim-src" / "archsim.cc")
    copy(out / "machine_params.h", env / "archsim-src" / "machine_params.h")
    copy(out / "marks.h", env / "archsim-src" / "marks.h")
    kit = env / "kit" / "kernels"
    if kit.exists():
        shutil.rmtree(kit)
    kit.mkdir(parents=True)
    for p in sorted((out / "kit").glob("*.json")):
        copy(p, kit / p.name)
    private = TASK / "tests" / "private"
    if private.exists():
        shutil.rmtree(private)
    copy(out / "hidden" / "cases.jsonl", private / "cases.jsonl")
    copy(out / "hidden" / "truth.json", private / "truth.json")
    copy(out / "marks.json", private / "marks.json")
    for target in (private / "model", TASK / "solution" / "model"):
        if target.exists():
            shutil.rmtree(target)
        copy(env / "archsim-src" / "archsim.cc", target / "archsim.cc")
        copy(out / "machine_params.h", target / "machine_params.h")
        copy(env / "simjob" / "card.py", target / "card.py")
    copy(env / "wr2kit" / "wr2kit", private / "model" / "wr2kit")
    copy(env / "wr2kit", TASK / "tests" / "wr2kit")
    copy(out / "marks.json", TASK / "solution" / "marks.json")
    print("staged")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))

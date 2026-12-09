"""Copies the game's own sources into the verifier's build context (tests/runner), which cannot
see environment/: the engine and the game runner crates, the sandbox source and the archive
unpacker. Run after any change to them; check_task.py fails while the copies differ.

Usage: python3 -I scripts/sync_runner.py
"""

import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
APP = TASK / "environment" / "app"
RUNNER = TASK / "tests" / "runner"
PAIRS = [
    (APP / "engine", RUNNER / "engine"),
    (APP / "arena", RUNNER / "arena"),
    (APP / "host" / "seat_host.c", RUNNER / "host" / "seat_host.c"),
    (TASK / "environment" / "build" / "unpack.py", RUNNER / "unpack.py"),
]
SKIP = shutil.ignore_patterns("target", "__pycache__", ".DS_Store")


def main():
    for src, dst in PAIRS:
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=SKIP)
        else:
            shutil.copy2(src, dst)
        print(f"{src.relative_to(TASK)} -> {dst.relative_to(TASK)}")


if __name__ == "__main__":
    main()

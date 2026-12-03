"""Copies the simulator crate and the plugin host source from environment/app into
tests/runner, so the separate image builds the same replay and host programs from the same
source. Run it after any change to either; checks/check_task.py compares the two copies."""

import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SRC = TASK / "environment" / "app"
DST = TASK / "tests" / "runner"


def main():
    for name in ("sim", "host"):
        target = DST / name
        if target.exists():
            shutil.rmtree(target)
    shutil.copytree(SRC / "sim", DST / "sim", ignore=shutil.ignore_patterns("target"))
    (DST / "host").mkdir(parents=True)
    shutil.copy2(SRC / "host" / "sluice_host.c", DST / "host" / "sluice_host.c")
    print("synced", DST)


if __name__ == "__main__":
    main()

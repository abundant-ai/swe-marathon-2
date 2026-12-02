"""Copy the shared modules into each task that uses them, or check the copies.

A task is uploaded and built from its own directory, so it cannot import from
this folder at run time. Each shared module is therefore copied into the tasks
at the places listed here. The copies are byte-identical to the originals.

    python commons/sync.py           # write the copies
    python commons/sync.py --check   # exit 1 and list any copy that differs
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKS = HERE.parent
# Original under shared/ -> every place a task keeps a copy, relative to TASKS.
COPIES: dict[str, tuple[str, ...]] = {
    "process_rules.py": (
        "orange/environment/resources/orange_runtime/worker/process_rules.py",
        "strawberry/common/process_rules.py",
    ),
    "reward_rule.py": (
        "orange/tests/verifier/reward_rule.py",
        "strawberry/tests/verifier/reward_rule.py",
    ),
}


def stale() -> list[str]:
    """List the copies that are missing or differ from their original.

    Returns:
        Paths relative to the tasks folder; empty when every copy is current.
    """
    return [
        place
        for name, places in COPIES.items()
        for place in places
        if not (TASKS / place).is_file()
        or (TASKS / place).read_bytes() != (HERE / "shared" / name).read_bytes()
    ]


def sync() -> list[str]:
    """Rewrite every stale copy from its original.

    Returns:
        The copies that were written.
    """
    written = stale()
    for name, places in COPIES.items():
        for place in places:
            if place in written:
                shutil.copyfile(HERE / "shared" / name, TASKS / place)
    return written


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="Report, do not write")
    if parser.parse_args().check:
        differing = stale()
        print("\n".join(differing) or "All copies are current")
        raise SystemExit(1 if differing else 0)
    print("\n".join(sync()) or "All copies are current")

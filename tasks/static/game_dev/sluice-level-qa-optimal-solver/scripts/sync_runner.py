"""Sync only the ordinary rules library and host into the separate grader.

The grader's manifest, library wrapper, whole-plan validator and replay executable
are private extensions. They must never be copied into the candidate source tree
or deleted by a public-core sync. checks/check_task.py checks the shared bytes.
"""

import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SRC = TASK / "environment" / "app"
DST = TASK / "tests" / "runner"


def main() -> None:
    """Copy the two shared game files and host while preserving private extensions.

    Returns:
        None. Updates only Cargo.lock, src/lib.rs and the host source in tests/runner.

    Raises:
        OSError: A required shared source cannot be read or copied.
    """
    for relative in ("Cargo.lock", "src/lib.rs"):
        target = DST / "sim" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC / "sim" / relative, target)
    (DST / "host").mkdir(parents=True, exist_ok=True)
    shutil.copy2(SRC / "host" / "sluice_host.c", DST / "host" / "sluice_host.c")
    print("synced", DST)


if __name__ == "__main__":
    main()

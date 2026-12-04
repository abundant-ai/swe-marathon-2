"""Install the trusted Python source using only the available standard library."""

import shutil
from pathlib import Path


def main() -> None:
    """Copy guard.py into the executable entry point from the build working directory.

    Raises:
        OSError: The source cannot be read or its installation cannot be written.
    """
    entry = Path("bin/guard")
    entry.parent.mkdir()
    shutil.copyfile("guard.py", entry)
    entry.chmod(0o755)


if __name__ == "__main__":
    main()

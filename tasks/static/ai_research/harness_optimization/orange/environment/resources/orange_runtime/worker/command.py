"""Start a CLI command with the worker process restrictions."""

import os
import sys

sys.path.insert(0, "/opt/resources")

from orange_runtime.worker.sandbox import restrict_processes


def main() -> None:
    """Install the process restrictions, then execute the command in argv."""
    if len(sys.argv) < 2:
        raise ValueError("Missing application executable")
    restrict_processes()
    os.execvpe(sys.argv[1], sys.argv[1:], os.environ)


if __name__ == "__main__":
    main()

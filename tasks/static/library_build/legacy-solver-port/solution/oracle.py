"""Install the supplied PM7 port into a fresh application workspace."""

from pathlib import Path
import shutil
from typing import NamedTuple


class OracleContext(NamedTuple):
    """Application paths provided by the task runner."""

    workspace: Path


def oracle(context: OracleContext) -> None:
    """Stage the runnable solver in the same directory used by a candidate.

    Args:
        context: Application workspace containing the parameter tables and examples.
            The oracle needs only the destination path.

    Raises:
        OSError: The solver cannot be copied into the workspace.
    """
    shutil.copytree(
        Path(__file__).resolve().parent / "solver",
        context.workspace / "solver",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


if __name__ == "__main__":
    oracle(OracleContext(workspace=Path("/workspace")))

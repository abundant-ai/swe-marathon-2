"""Reference solution: install the original game behind the required interface.

usage: oracle.py [TARGET]   (default /app/game)

Everything installed comes from this folder: the `refgame` package with its art and
licence, and a `game.py` that exposes its `Game` class.
"""

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

ENTRY = '"""Nine Floors: the original game."""\n\nfrom refgame.game import Game\n\n__all__ = ["Game"]\n'


@dataclass(frozen=True)
class OracleContext:
    """Where the reference package is and where the game is delivered."""

    source: Path
    application: Path


def oracle(context: OracleContext) -> None:
    """Copy the reference package into the delivery directory and add its entry module.

    Args:
        context: The solution folder and the delivery directory.

    Raises:
        RuntimeError: The reference package is missing from the solution folder.
    """
    package = context.source / "refgame"
    if not (package / "game.py").is_file():
        raise RuntimeError(f"the reference package is missing from {context.source}")
    context.application.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(context.application / "refgame", ignore_errors=True)
    shutil.copytree(
        package,
        context.application / "refgame",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copyfile(context.source / "LICENSE", context.application / "LICENSE")
    (context.application / "game.py").write_text(ENTRY)
    print(f"installed the original game in {context.application}")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/game")
    oracle(OracleContext(Path(__file__).resolve().parent, target))

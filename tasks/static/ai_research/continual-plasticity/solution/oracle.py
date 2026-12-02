"""Reference solution driver: install the learner package.

The learner is the paper's continual backpropagation. The package next to
this file is copied into ``<app>/learner``, which is the whole deliverable.
Nothing is run and no other file is written.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

SOLUTION = Path(__file__).resolve().parent


def install(app: Path) -> list[Path]:
    """Replace ``<app>/learner`` with the learner's Python files.

    Whatever was at ``<app>/learner`` before is removed first, so the
    directory ends up holding the package's ``.py`` files and nothing else.

    Args:
        app: The workspace root.

    Returns:
        The installed files, sorted.
    """
    target = app / "learner"
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    installed = []
    for source in sorted((SOLUTION / "learner").glob("*.py")):
        installed.append(Path(shutil.copyfile(source, target / source.name)))
    return installed


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser whose default workspace is ``/app``.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", type=Path, default=Path("/app"))
    return parser


def main(argv: list[str] | None = None) -> int:
    """Install the learner package.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero when at least the package's ``__init__.py`` was installed.
    """
    args = build_parser().parse_args(argv)
    names = {path.name for path in install(args.app)}
    return 0 if "__init__.py" in names else 1


if __name__ == "__main__":
    raise SystemExit(main())

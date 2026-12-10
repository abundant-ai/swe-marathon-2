"""The file and import rules of a learner package, checked without importing it."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

MAX_SOURCE_BYTES = 512 * 1024
ALLOWED_PACKAGES = ("jax", "numpy")
ALLOWED_MODULES = ("runner.specs",)
DYNAMIC_IMPORTS = ("importlib", "__import__")


def _import_allowed(module: str, package: str) -> bool:
    """Return whether an absolute import of ``module`` is permitted inside ``package``."""
    root = module.split(".")[0]
    if root == package or root in ALLOWED_PACKAGES or module in ALLOWED_MODULES:
        return True
    return root in sys.stdlib_module_names and root not in DYNAMIC_IMPORTS


def _import_problems(source: bytes, relative: Path, package: str) -> list[str]:
    """List the imports in one source file that the rules do not permit."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        return [f"{relative} cannot be parsed: {error}"]
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
            if node.module == "runner":
                names = [f"runner.{alias.name}" for alias in node.names]
        elif (
            isinstance(node, ast.Name)
            and node.id == "__import__"
            and isinstance(node.ctx, ast.Load)
        ):
            names = ["__import__"]
        else:
            continue
        problems += [
            f"{relative} imports {name}"
            for name in names
            if not _import_allowed(name, package)
        ]
    return problems


def package_problems(package: Path) -> list[str]:
    """List the ways a learner package breaks the file and import rules.

    The package holds only regular ``.py`` files, at most 512 KiB in total,
    with no symbolic links. ``__pycache__`` directories are skipped: their
    contents are not inspected, counted or loaded. Imports are limited to the
    package itself, ``runner.specs``, JAX, NumPy and the Python standard
    library, without ``importlib`` or ``__import__``.

    Args:
        package: The learner package directory.

    Returns:
        One sentence per problem; empty when the package is acceptable.
    """
    if not package.is_dir() or package.is_symlink():
        return [f"{package.name} is not a directory"]
    if not (package / "__init__.py").is_file():
        return [f"{package.name}/__init__.py is missing"]
    problems: list[str] = []
    total = 0
    for directory, subdirs, files in os.walk(package, followlinks=False):
        for name in [name for name in subdirs if name == "__pycache__"]:
            if not (Path(directory) / name).is_symlink():
                subdirs.remove(name)
        for name in subdirs + files:
            item = Path(directory) / name
            relative = item.relative_to(package)
            if item.is_symlink():
                problems.append(f"{relative} is a symbolic link")
            elif item.is_file():
                if item.suffix != ".py":
                    problems.append(f"{relative} is not a Python source file")
                    continue
                total += item.stat().st_size
                if total <= MAX_SOURCE_BYTES:
                    problems += _import_problems(
                        item.read_bytes(), relative, package.name
                    )
            elif not item.is_dir():
                problems.append(f"{relative} is not a regular file")
    if total > MAX_SOURCE_BYTES:
        problems.append(
            f"package holds {total} bytes of source, more than {MAX_SOURCE_BYTES}"
        )
    return problems

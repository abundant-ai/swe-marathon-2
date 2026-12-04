"""Apply the task-owned Modal adapter to a clean, pinned Harbor checkout."""

from __future__ import annotations

import argparse
import difflib
import subprocess
from pathlib import Path


def git_output(checkout: Path, *arguments: str) -> str:
    """Read Git metadata without changing the supplied checkout.

    Args:
        checkout: Harbor repository being checked before patching.
        arguments: Literal Git arguments, passed without a shell.

    Returns:
        Standard output with trailing whitespace removed.

    Raises:
        subprocess.CalledProcessError: Git cannot complete the requested read.
    """
    return subprocess.check_output(
        ["git", "-C", str(checkout), *arguments], text=True
    ).rstrip()


def adapter_patch(source: Path) -> str:
    """Combine the integration hook and maintained files into one atomic patch.

    Args:
        source: Directory containing this script, harbor.patch, and adapter files.

    Returns:
        A Git patch containing the hook, adapter modules, and both test suites.
        Reading these sources does not modify the task or Harbor checkout.
    """
    files = {
        "modal_sidecars/__init__.py": "src/harbor/environments/modal_sidecars/__init__.py",
        "modal_sidecars/config.py": "src/harbor/environments/modal_sidecars/config.py",
        "modal_sidecars/strategy.py": "src/harbor/environments/modal_sidecars/strategy.py",
        "tests/test_modal_sidecars.py": "tests/unit/environments/test_modal_sidecars.py",
        "tests/test_modal_sidecars_live.py": "tests/integration/environments/test_modal_sidecars_live.py",
    }
    parts = [(source / "harbor.patch").read_text()]
    for relative, target in files.items():
        lines = (source / relative).read_text().splitlines(keepends=True)
        parts.append(f"diff --git a/{target} b/{target}\nnew file mode 100644\n")
        parts.extend(
            difflib.unified_diff([], lines, fromfile="/dev/null", tofile=f"b/{target}")
        )
    return "".join(parts)


def prepare(checkout: Path, source: Path) -> None:
    """Install the adapter only into a clean checkout at the recorded revision.

    Use a disposable checkout under the task's experiment directory. This does
    not install Python packages, create commits, or alter Oddish. Git validates
    the complete patch before applying it, including the newly added files.

    Args:
        checkout: Root of the isolated Harbor working tree to modify.
        source: Task-owned adapter directory, including base-revision.txt.

    Raises:
        ValueError: The destination is not a clean root checkout at the exact pin.
        subprocess.CalledProcessError: Git cannot validate or apply the patch.
    """
    checkout = checkout.resolve()
    if Path(git_output(checkout, "rev-parse", "--show-toplevel")).resolve() != checkout:
        raise ValueError("Pass the root of an isolated Harbor checkout")
    expected = (source / "base-revision.txt").read_text().strip()
    if git_output(checkout, "rev-parse", "HEAD") != expected:
        raise ValueError(f"Harbor must be checked out at {expected}")
    if git_output(checkout, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Harbor checkout must be clean; existing edits are preserved")
    patch = adapter_patch(source)
    command = ["git", "-C", str(checkout), "apply"]
    subprocess.run([*command, "--check", "-"], input=patch, text=True, check=True)
    subprocess.run([*command, "-"], input=patch, text=True, check=True)


def main() -> None:
    """Parse the checkout location and apply the task's maintained adapter."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    arguments = parser.parse_args()
    prepare(arguments.checkout, Path(__file__).resolve().parent)
    print(f"Applied native Modal sidecars to {arguments.checkout.resolve()}")


if __name__ == "__main__":
    main()

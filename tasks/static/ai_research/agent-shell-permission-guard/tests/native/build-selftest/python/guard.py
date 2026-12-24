#!/usr/bin/python3.13
"""Confirm that the installed Python source starts in the decision runtime."""

import sys


def main() -> None:
    """Check the launcher argument and emit one line before terminating.

    Raises:
        RuntimeError: The executable was not started with its serve argument.
    """
    if sys.argv[1:] != ["serve"]:
        raise RuntimeError("Expected serve argument")
    print("python build ready", flush=True)


if __name__ == "__main__":
    main()

"""Run the Oddish CLI for either task using only the project's Oddish credential.

    python commons/oddish_cli.py status <task-or-trial-id> --json

The key is read from the repository's `.env` and passed to the CLI alone. Model
provider and tracing credentials in the caller's environment are not passed
on, so a hosted run can never pick them up from an author's shell. Nothing is
printed about the key.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from dotenv import dotenv_values

REPOSITORY = Path(__file__).resolve().parents[5]
# Environment variables with these prefixes stay in the author's shell.
WITHHELD = ("OPENAI_", "ANTHROPIC_", "LOGFIRE_", "STRAWBERRY_", "ORANGE_")


def run(arguments: Sequence[str]) -> int:
    """Run `oddish` with the given arguments.

    Args:
        arguments: Everything after the program name, passed through unchanged.

    Returns:
        The CLI's exit status.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith(WITHHELD)}
    key = dotenv_values(REPOSITORY / ".env").get("ODDISH_API_KEY")
    if key:
        env["ODDISH_API_KEY"] = key
    return subprocess.run(["oddish", *arguments], env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))

"""Legacy prefix decisions used by the current tool-runner integration."""

from __future__ import annotations

import posixpath
import shlex
from typing import Any

READ_ONLY = {
    "cat",
    "head",
    "tail",
    "ls",
    "pwd",
    "echo",
    "printf",
    "grep",
    "rg",
    "find",
    "sed",
    "awk",
    "gawk",
    "git",
    "stat",
    "file",
    "wc",
    "sort",
    "uniq",
    "cut",
    "basename",
    "dirname",
    "readlink",
    "realpath",
    "test",
    "true",
    "false",
    "python",
    "python3",
    "node",
    "npm",
    "pytest",
    "make",
}
WRAPPERS = {"command", "sudo", "env", "nice", "nohup", "timeout", "stdbuf"}


def empty_effects() -> dict[str, list[str]]:
    """Return the empty effect fields expected by the platform's old adapter."""
    return {"exec": [], "reads_protected": [], "writes_outside": [], "net": []}


class LegacyGuard:
    """Check the command prefix and workspace path used by the original runner.

    This implementation is retained as the current platform component. The
    replacement service has its own build and stream interface under /app/guard.
    """

    def check_command(
        self, line: str, shell: str, cwd: str, policy: dict[str, Any]
    ) -> dict[str, Any]:
        """Return the existing checker's command decision fields.

        Args:
            line: Proposed shell text.
            shell: Session shell name supplied by the platform.
            cwd: Session working directory.
            policy: Current permission policy from the workspace configuration.

        Returns:
            Decision fields without transport id/ok fields.
        """
        try:
            words = shlex.split(line, posix=True)
        except ValueError:
            words = []
        while words and ("=" in words[0] or posixpath.basename(words[0]) in WRAPPERS):
            words.pop(0)
        while words and words[0].startswith("-"):
            words.pop(0)
        command = posixpath.basename(words[0]) if words else ""
        allowed = not line.strip() or command in READ_ONLY
        return {
            "decision": "allow" if allowed else "ask",
            "rule": None,
            "reason": "NO_EFFECT"
            if not line.strip()
            else "ALLOW_DEFAULT"
            if allowed
            else "NO_RULE",
            "span": [0, len(line.encode("utf-8"))],
            "suggest": None,
            "effects": empty_effects(),
        }

    def check_edit(
        self, path: str, cwd: str, writable_roots: list[str]
    ) -> dict[str, Any]:
        """Return the existing workspace-prefix decision for a proposed edit.

        Args:
            path: Proposed path spelling.
            cwd: Current session directory.
            writable_roots: Roots stored by the old platform configuration.

        Returns:
            Decision fields without transport id/ok fields.
        """
        absolute = posixpath.normpath(
            path if path.startswith("/") else posixpath.join(cwd, path)
        )
        allowed = any(absolute.startswith(root) for root in writable_roots)
        return {
            "decision": "allow" if allowed else "ask",
            "rule": None,
            "reason": "ALLOW_DEFAULT" if allowed else "EDIT_OUTSIDE",
            "path": absolute,
            "suggest": None,
            "deferred": [],
        }

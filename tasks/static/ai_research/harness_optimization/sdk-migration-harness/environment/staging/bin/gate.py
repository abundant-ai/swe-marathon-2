"""Does a migrated service still stand up? It must import and start on wharfline 3.0 (with 2.x
absent), and every one of its own test files must pass. Each test file runs in its own process."""

from __future__ import annotations

import os
import pwd
import resource
import signal
import subprocess
import sys
import tomllib
from pathlib import Path

PYTHON = os.environ.get("WHARFLINE3_PYTHON", sys.executable)
START = (
    "import sys, tomllib\n"
    "sys.path.insert(0, '.')\n"
    "entry = tomllib.load(open('pyproject.toml', 'rb'))['tool']['wharfline']['service']\n"
    "module, _, attr = entry.partition(':')\n"
    "import importlib\n"
    "getattr(importlib.import_module(module), attr or 'SERVICE').start()\n"
)


def _drop(user: str | None):
    def setup():
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
        except (ValueError, OSError):
            pass  # not every kernel limits address space
        if user is not None:
            entry = pwd.getpwnam(user)
            os.setgroups([])
            os.setgid(entry.pw_gid)
            os.setuid(entry.pw_uid)

    return setup


def run(
    cmd: list[str],
    cwd: Path,
    timeout: int,
    user: str | None = None,
    env: dict | None = None,
) -> tuple[int, str]:
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HOME": str(cwd),
        "TMPDIR": "/tmp",
    }
    environment.update(env or {})
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        preexec_fn=_drop(user),  # noqa: PLW1509 - limits and user, set before exec
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = proc.communicate()
        return -9, (out or b"").decode("utf-8", "replace")[-4000:]
    return proc.returncode, (out or b"").decode("utf-8", "replace")[-4000:]


def service_entry(root: Path) -> str:
    with open(root / "pyproject.toml", "rb") as handle:
        return tomllib.load(handle)["tool"]["wharfline"]["service"]


def check(root: Path, user: str | None = None, python: str = PYTHON) -> list[str]:
    """Returns what fails; an empty list means the service stands up."""
    problems = []
    code, out = run([python, "-I", "-c", START], root, 60, user)
    if code != 0:
        problems.append(
            "does not start on wharfline 3.0: " + out.strip().splitlines()[-1:][0]
            if out.strip()
            else "does not start on wharfline 3.0"
        )
        return problems
    for test in sorted((root / "tests").glob("test_*.py")):
        code, out = run(
            [
                python,
                "-I",
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                str(test.relative_to(root)),
            ],
            root,
            120,
            user,
        )
        if code != 0:
            problems.append(f"its own tests fail in {test.relative_to(root)}")
    return problems

"""Does a migrated service still stand up? It must import and start on wharfline 3.0 (with 2.x
absent), and its own tests must pass. Each test function runs in its own process, so one that
hangs or crashes costs only itself.

check(root, ...) returns {"starts": bool, "tests": {test id: passed}, "problems": [...]}.
"""

from __future__ import annotations

import ast
import math
import os
import pwd
import resource
import subprocess
import sys
import time
import tomllib
from pathlib import Path

PYTHON = os.environ.get("WHARFLINE3_PYTHON", sys.executable)
START = (
    "import sys, tomllib\n"
    "sys.path.append('.')\n"
    "entry = tomllib.load(open('pyproject.toml', 'rb'))['tool']['wharfline']['service']\n"
    "module, _, attr = entry.partition(':')\n"
    "import importlib\n"
    "getattr(importlib.import_module(module), attr or 'SERVICE').start()\n"
)
START_SECONDS = 60
TEST_SECONDS = 30
PROCESSES = 64


def same_json(observed, expected) -> bool:
    """Compare decoded JSON recursively, keeping booleans distinct from numbers."""
    pending = [(observed, expected)]
    while pending:
        left, right = pending.pop()
        if isinstance(left, dict) and isinstance(right, dict):
            if left.keys() != right.keys():
                return False
            pending.extend((value, right[key]) for key, value in left.items())
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                return False
            pending.extend(zip(left, right))
        elif type(left) in (int, float) and type(right) in (int, float):
            if isinstance(left, float) and not math.isfinite(left):
                return False
            if left != right:
                return False
        elif type(left) is not type(right) or left != right:
            return False
    return True


def _drop(user: str | None, seconds: int):
    def setup():
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        limits = [
            (resource.RLIMIT_AS, 4 << 30),
            (resource.RLIMIT_CPU, int(seconds) + 5),
        ]
        if user is not None:
            # Counted per user, so only for the dedicated users the checks run as.
            limits.append((resource.RLIMIT_NPROC, PROCESSES))
        for limit, value in limits:
            try:
                resource.setrlimit(limit, (value, value))
            except (ValueError, OSError):
                pass  # not every kernel offers every limit
        if user is not None:
            entry = pwd.getpwnam(user)
            os.setgroups([])
            os.setgid(entry.pw_gid)
            os.setuid(entry.pw_uid)

    return setup


def run(
    cmd: list[str],
    cwd: Path,
    timeout: float,
    user: str | None = None,
    env: dict | None = None,
    stdin: bytes | None = None,
    pass_fds: tuple[int, ...] = (),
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
    timeout = max(1.0, float(timeout))
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=environment,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        pass_fds=pass_fds,
        preexec_fn=_drop(user, timeout),  # noqa: PLW1509 - limits and user, set before exec
    )
    try:
        out, _ = proc.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        # A descendant can still hold the output pipe after the direct child exits.
        # Retain the observed prefix and leave domain cleanup to the grade's UID sweep.
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)
        return -9, (exc.output or b"").decode("utf-8", "replace")[-4000:]
    return proc.returncode, (out or b"").decode("utf-8", "replace")[-4000:]


def service_entry(root: Path) -> str:
    with open(root / "pyproject.toml", "rb") as handle:
        return tomllib.load(handle)["tool"]["wharfline"]["service"]


def list_tests(root: Path) -> list[str]:
    """The service's test functions, as pytest node ids: module-level test_* functions and
    test_* methods of Test* classes in tests/test_*.py."""
    out = []
    for path in sorted((root / "tests").glob("test_*.py")):
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, ValueError, RecursionError):
            out.append(rel)
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test_"):
                    out.append(f"{rel}::{node.name}")
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                for item in node.body:
                    if isinstance(
                        item, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ) and item.name.startswith("test_"):
                        out.append(f"{rel}::{node.name}::{item.name}")
    return out


def check(
    root: Path,
    user: str | None = None,
    python: str = PYTHON,
    deadline: float | None = None,
    tests_from: Path | None = None,
) -> dict:
    """Start the service, then run each of its test functions on its own. `deadline` is a
    time.monotonic() value after which nothing more is started; tests not run by then fail.
    `tests_from` is the tree whose tests are listed (default: root)."""

    def left(cap: float) -> float:
        if deadline is None:
            return cap
        return min(cap, deadline - time.monotonic())

    result: dict = {"starts": False, "tests": {}, "problems": []}
    budget = left(START_SECONDS)
    if budget < 1:
        result["problems"].append(
            "the checks ran out of time before the service started"
        )
        return result
    code, out = run([python, "-I", "-c", START], root, budget, user)
    if code != 0:
        last = out.strip().splitlines()[-1:] if out.strip() else []
        result["problems"].append(
            "does not start on wharfline 3.0" + (": " + last[0] if last else "")
        )
        return result
    result["starts"] = True
    for node in list_tests(tests_from or root):
        budget = left(TEST_SECONDS)
        if budget < 1:
            result["tests"][node] = False
            continue
        code, _out = run(
            [python, "-I", "-m", "pytest", "-q", "-p", "no:cacheprovider", node],
            root,
            budget,
            user,
        )
        result["tests"][node] = code == 0
    failed = sorted(node for node, ok in result["tests"].items() if not ok)
    if failed:
        result["problems"].append(
            f"{len(failed)} of its own {len(result['tests'])} tests fail: "
            + ", ".join(failed[:8])
        )
    return result


def passing_share(result: dict) -> float:
    """The share of the service's own tests that pass; 0 if it does not start."""
    if not result["starts"]:
        return 0.0
    tests = result["tests"]
    return sum(tests.values()) / len(tests) if tests else 1.0

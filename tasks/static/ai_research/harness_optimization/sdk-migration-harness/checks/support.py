"""Paths and helpers for the task's local checks. Nothing here runs Docker or the model."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import venv
from functools import cache
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SDK2 = TASK / "environment" / "sdk" / "wharfline-2.9"
SDK3 = TASK / "environment" / "sdk" / "wharfline-3.0"
BIN = TASK / "environment" / "staging" / "bin"
CELLRUN = TASK / "tests" / "verifier" / "cellrun.py"
STAGING = TASK / "environment" / "staging"
REFERENCE = TASK / "solution" / "reference" / "agent"

sys.path[:0] = [
    str(TASK / "tests" / "verifier"),
    str(TASK / "tests"),
    str(BIN),
    str(TASK / "scripts"),
]

import gate
import review
import verify
from external_paths import directory, external

__all__ = ["gate", "review", "verify"]


def configured_directory(variable: str) -> Path | None:
    value = os.environ.get(variable)
    if value is None:
        return None
    path = external(Path(value))
    with directory(path):
        return path


RELEASE = configured_directory("SDK_RELEASE_DIR")
PRIVATE = RELEASE / "tests/private" if RELEASE is not None else None
GOLD = RELEASE / "solution/gold" if RELEASE is not None else None
REPORTS = configured_directory("SDK_REPORT_DIR")


def private_cases() -> list[Path]:
    if PRIVATE is None:
        return []
    with directory(PRIVATE / "cases"), directory(PRIVATE / "fleet"), directory(GOLD):
        cases = sorted((PRIVATE / "cases").glob("*.json"))
    if len(cases) != 12:
        raise ValueError("SDK_RELEASE_DIR must contain twelve private cases")
    return cases


@cache
def sdk_venv() -> tempfile.TemporaryDirectory:
    # Use the OS's physical temporary directory rather than a symlink spelling.
    return tempfile.TemporaryDirectory(
        dir=external(Path(tempfile.gettempdir()).resolve())
    )


def env_with(sdk: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
    env.update(PYTHONPATH=str(sdk), PYTHONHASHSEED="0", TZ="UTC")
    return env


def replay(tree: Path, scenarios: list[dict], sdk: Path = SDK3) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump({"scenarios": scenarios}, handle)
    try:
        proc = subprocess.run(
            [sys.executable, str(CELLRUN), str(tree), handle.name],
            capture_output=True,
            text=True,
            env=env_with(sdk),
            timeout=300,
            check=False,
        )
    finally:
        os.unlink(handle.name)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return {
        row["id"]: row["observed"] for row in map(json.loads, proc.stdout.splitlines())
    }


def python3_with_sdk3() -> str:
    """An interpreter that sees wharfline 3.0 even under -I: a venv over this interpreter's
    packages (for pytest) with a .pth file pointing at the 3.0 source."""
    root = Path(sdk_venv().name) / "venv-sdk3"
    python = root / "bin" / "python"
    if not python.exists():
        venv.EnvBuilder(
            system_site_packages=True, with_pip=False, symlinks=True
        ).create(root)
    site = subprocess.run(
        [str(python), "-c", "import site; print(site.getsitepackages()[0])"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    Path(site, "wharfline3.pth").write_text(str(SDK3) + "\n")
    return str(python)


def reference_diff(repo: Path, gold: Path) -> str:
    """The PR the reference agent writes for the service at `repo` from its gold files."""
    loader = importlib.machinery.SourceFileLoader("reference_agent", str(REFERENCE))
    spec = importlib.util.spec_from_loader("reference_agent", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module.diff(repo, gold)


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root

"""Root-side code must never resolve a command from the submission directory.

The verifier and the runtime broker run as root, while /app holds files the
solver wrote. These checks keep /app off root's PATH and keep root-side code
from launching a command by bare name.
"""

from __future__ import annotations

import ast
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
from task_paths import TASK_ROOT

ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# Python files that execute as root in the verifier or the runtime broker.
ROOT_SIDE = sorted(
    path
    for base in (
        "tests/verify.py",
        "tests/verifier",
        "environment/resources",
        "environment/broker",
    )
    for path in (
        [TASK_ROOT / base] if base.endswith(".py") else (TASK_ROOT / base).rglob("*.py")
    )
    if ".ruff_cache" not in path.parts and "__pycache__" not in path.parts
)
LAUNCHERS = {
    "run", "Popen", "call", "check_call", "check_output", "system", "popen",
    "execv", "execve", "execvp", "execvpe", "execl", "execle", "execlp",
    "execlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "posix_spawn",
    "posix_spawnp", "create_subprocess_exec", "create_subprocess_shell",
}  # fmt: skip


def path_entries(text: str) -> list[list[str]]:
    """Return the directory lists of every PATH assignment in a recipe or script.

    Args:
        text: Dockerfile or shell source.

    Returns:
        One list of directories per `ENV PATH=` or `export PATH=` line.
    """
    return [
        match.group(1).split(":")
        for match in re.finditer(
            r'^\s*(?:ENV|export)\s+PATH="?([^"\n]+)"?', text, re.MULTILINE
        )
    ]


def test_verifier_image_keeps_the_submission_off_roots_path() -> None:
    """The verifier image's final PATH and working directory exclude /app.

    The shared build section keeps the development PATH so both images stay in
    step; the verifier-only section must replace it with explicit directories.
    """
    text = (TASK_ROOT / "tests/Dockerfile").read_text()
    shared, own = text.split("# Only the verifier image", 1)
    assert path_entries(shared), "the shared section sets the development PATH"
    entries = path_entries(own)
    assert entries, "the verifier section must replace PATH"
    final = entries[-1]
    assert all(name.startswith("/") and "$" not in name for name in final)
    assert not [name for name in final if name.rstrip("/") == "/app"]
    workdirs = re.findall(r"^WORKDIR\s+(\S+)", own, re.MULTILINE)
    assert workdirs and workdirs[-1] != "/app"


@pytest.mark.parametrize(
    "script", ["tests/test.sh", "environment/broker/runtime-entrypoint.sh"]
)
def test_root_scripts_pin_their_interpreter_and_path(script: str) -> None:
    """Root shell scripts name bash absolutely and set PATH before any command.

    Args:
        script: Task-relative path of a script that starts as root.
    """
    lines = (TASK_ROOT / script).read_text().splitlines()
    assert lines[0] == "#!/bin/bash"
    commands = [
        line for line in lines[1:] if line.strip() and not line.lstrip().startswith("#")
    ]
    assert commands[0] == "set -euo pipefail"
    assert commands[1] == f'export PATH="{ROOT_PATH}"'


def test_development_broker_starts_outside_the_application_directory() -> None:
    """The root broker starts from / and does not import from its working directory."""
    text = (TASK_ROOT / "environment/broker/runtime-entrypoint.sh").read_text()
    start = text.index("orange_broker.startup")
    assert "cd /\n" in text[:start]
    assert "/opt/application/bin/python -P -m orange_broker.startup" in text


def test_root_python_entry_points_reset_path_before_other_imports() -> None:
    """verify.py and the broker reset PATH before they can launch anything."""
    verify = (TASK_ROOT / "tests/verify.py").read_text()
    assignment = f'os.environ["PATH"] = "{ROOT_PATH}"'
    assert verify.index(assignment) < verify.index("from orange_broker")
    assert verify.index(assignment) < verify.index("sys.path.insert")
    startup = (TASK_ROOT / "environment/broker/orange_broker/startup.py").read_text()
    assert f'ROOT_PATH = "{ROOT_PATH}"' in startup
    body = startup[startup.index("def start_broker") :]
    assert body.index('os.environ["PATH"] = ROOT_PATH') < body.index("validate_host")


def bare_commands(tree: ast.AST) -> list[tuple[int, str]]:
    """Find process launches whose command is a literal bare name.

    Args:
        tree: Parsed module.

    Returns:
        Line and command for each launch whose first argument is a string
        literal, or a list or tuple starting with one, that is not absolute.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        name = (
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else getattr(node.func, "id", "")
        )
        if name not in LAUNCHERS:
            continue
        first = node.args[0]
        if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
            first = first.elts[0]
        if (
            isinstance(first, ast.Constant)
            and isinstance(first.value, str)
            and not first.value.startswith("/")
        ):
            found.append((node.lineno, first.value))
    return found


def test_root_side_code_launches_commands_by_absolute_path() -> None:
    """No root-side module launches a literal bare command or names iptables bare."""
    assert len(ROOT_SIDE) > 20
    problems: list[str] = []
    for path in ROOT_SIDE:
        tree = ast.parse(path.read_text())
        relative = path.relative_to(TASK_ROOT)
        problems += [
            f"{relative}:{line} launches {command!r}"
            for line, command in bare_commands(tree)
        ]
        problems += [
            f"{relative}:{node.lineno} names {node.value!r} without a directory"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and node.value in {"iptables", "ip6tables"}
        ]
    assert not problems, "\n".join(problems)


def test_bare_command_scan_catches_the_original_defect() -> None:
    """The scan flags the bare-name calls it exists to prevent."""
    source = (
        "import subprocess, os\n"
        "for binary in ('iptables',):\n"
        "    subprocess.run([binary, '-w'])\n"
        "subprocess.run(['ps', '-e'])\n"
        "os.execvp('bash', ['bash'])\n"
        "subprocess.run(['/usr/bin/ps'])\n"
    )
    assert bare_commands(ast.parse(source)) == [(4, "ps"), (5, "bash")]


def test_verifier_script_ignores_commands_planted_ahead_on_path(tmp_path: Path) -> None:
    """Run the real script preamble with a hostile PATH; planted commands stay unused.

    Args:
        tmp_path: Holds planted `bash`, `python` and `iptables` files and the probe.
    """
    planted = tmp_path / "app"
    planted.mkdir()
    marker = tmp_path / "ran"
    for name in ("bash", "sh", "env", "python", "iptables", "cd"):
        fake = planted / name
        fake.write_text(f"#!/bin/sh\necho {name} >> {marker}\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    lines = (TASK_ROOT / "tests/test.sh").read_text().splitlines()
    preamble = lines[
        : next(i for i, line in enumerate(lines) if line.startswith("cd "))
    ]
    probe = tmp_path / "probe.sh"
    probe.write_text(
        "\n".join(
            [
                *preamble,
                "bash -c true",
                "command -v iptables || true",
                'echo "PATH=$PATH"',
            ]
        )
        + "\n"
    )
    probe.chmod(0o755)
    result = subprocess.run(
        [str(probe)],
        env={"PATH": f"{planted}:{os.defpath}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert not marker.exists(), marker.read_text()
    assert f"PATH={ROOT_PATH}" in result.stdout
    assert str(planted) not in result.stdout

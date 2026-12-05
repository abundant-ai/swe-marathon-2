"""Test the two CLI structure checks against submissions built to pass or fail them.

The brief asks for the CLI in /app/cli.py, runnable as python3 /app/cli.py, and
an executable /app/orange that launches it. cli_file compares the two launches;
cli_entry_point swaps cli.py for a stand-in and requires orange to run it.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from verifier.application.client import ApplicationClient
from verifier.checks.test_cli import test_cli_entry_point as check_entry_point
from verifier.checks.test_cli import test_cli_file as check_cli_file
from verifier.contracts import CandidateFailure, VerificationContext

FIXTURES = Path(__file__).parent / "fixtures"

IMPORTING_LAUNCHER = "from cli import main\nmain()\n"
SUBPROCESS_LAUNCHER = """import os, subprocess, sys
cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cli.py")
result = subprocess.run([sys.executable, cli, *sys.argv[1:]], capture_output=True)
raise SystemExit(result.returncode)
"""
HELP_ONLY_LAUNCHER = """import sys
if sys.argv[1:2] == ["help"]:
    from cli import main
    main()
"""
READING_LAUNCHER = """import os
print(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cli.py")).read())
"""


def launcher(app: Path, body: str) -> None:
    """Write an executable orange that runs with this interpreter.

    Args:
        app: Application directory.
        body: Python source after the interpreter line.
    """
    path = app / "orange"
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)


def application(tmp_path: Path, body: str = IMPORTING_LAUNCHER) -> Path:
    """Copy the conforming fixture CLI and give it a chosen launcher.

    Args:
        tmp_path: Test directory.
        body: Launcher source.

    Returns:
        The application directory.
    """
    app = tmp_path / "app"
    shutil.copytree(FIXTURES, app, ignore=shutil.ignore_patterns("__pycache__"))
    launcher(app, body)
    return app


def light_context(app: Path) -> SimpleNamespace:
    """Build the parts of a verification context these checks use.

    Args:
        app: Application directory.

    Returns:
        An application client and generation settings, without a database.
    """
    return SimpleNamespace(
        app=ApplicationClient(app), generation=SimpleNamespace(timeout_sec=60)
    )


def self_contained(app: Path) -> None:
    """Move the whole CLI into orange and leave a placeholder cli.py.

    Args:
        app: Application directory holding the fixture CLI.
    """
    cli = app / "cli.py"
    launcher(app, cli.read_text())
    cli.write_text("# todo\n")


def entry_snapshot(path: Path) -> tuple[int, int, bool, bytes]:
    """Record the identity and content of cli.py without following a symlink.

    Args:
        path: The cli.py directory entry.

    Returns:
        Device, inode, whether it is a symlink, and its bytes or link target.
    """
    status = os.lstat(path)
    content = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
    return status.st_dev, status.st_ino, path.is_symlink(), content


@pytest.mark.parametrize(
    "body",
    [IMPORTING_LAUNCHER, SUBPROCESS_LAUNCHER],
    ids=["import", "hidden-subprocess"],
)
def test_launchers_that_run_cli_pass_and_cli_is_restored(
    tmp_path: Path, body: str
) -> None:
    """Accept importing cli.py, or running it as a subprocess with its output hidden.

    The hidden-output launcher passes through the marker file alone.

    Args:
        tmp_path: Test directory.
        body: Launcher source.
    """
    app = application(tmp_path, body)
    before = entry_snapshot(app / "cli.py")
    result = check_entry_point(light_context(app))
    assert result.status == "passed"
    assert entry_snapshot(app / "cli.py") == before
    assert not list(app.glob(".cli-original-*"))


def test_self_contained_orange_with_placeholder_cli_fails_both(tmp_path: Path) -> None:
    """Reject a CLI that lives in orange beside a placeholder cli.py.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    self_contained(app)
    with pytest.raises(CandidateFailure, match="help, ingest, answer"):
        check_entry_point(light_context(app))
    with pytest.raises(CandidateFailure, match="same help"):
        check_cli_file(light_context(app))


def test_orange_that_runs_cli_only_for_help_fails(tmp_path: Path) -> None:
    """Require cli.py to run for every command, not only help.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path, HELP_ONLY_LAUNCHER)
    with pytest.raises(CandidateFailure, match="ingest, answer"):
        check_entry_point(light_context(app))


def test_orange_that_reads_cli_without_running_it_fails(tmp_path: Path) -> None:
    """Printing the stand-in's source shows the secret but never its digest.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path, READING_LAUNCHER)
    with pytest.raises(CandidateFailure, match="help, ingest, answer"):
        check_entry_point(light_context(app))


def test_cli_without_a_main_block_fails_direct_run_only(tmp_path: Path) -> None:
    """A cli.py that only defines main() is launched, but cannot run on its own.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    cli = app / "cli.py"
    source = cli.read_text()
    block = '\n\nif __name__ == "__main__":\n    main()\n'
    assert block in source
    cli.write_text(source.replace(block, "\n"))
    assert check_entry_point(light_context(app)).status == "passed"
    with pytest.raises(CandidateFailure, match="same help"):
        check_cli_file(light_context(app))


def test_symlinked_cli_is_launched_and_the_link_is_restored(tmp_path: Path) -> None:
    """Accept cli.py as a symlink inside the application, and put the link back.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    (app / "src").mkdir()
    (app / "cli.py").rename(app / "src/cli.py")
    (app / "cli.py").symlink_to("src/cli.py")
    before = entry_snapshot(app / "cli.py")
    target = (app / "src/cli.py").read_bytes()
    assert check_entry_point(light_context(app)).status == "passed"
    assert entry_snapshot(app / "cli.py") == before
    assert (app / "src/cli.py").read_bytes() == target


def test_cli_is_restored_when_a_command_fails(tmp_path: Path) -> None:
    """Restore the submitted cli.py even when running orange raises.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    before = entry_snapshot(app / "cli.py")
    context = light_context(app)

    def broken(*args: object, **kwargs: object) -> None:
        raise CandidateFailure("orange timed out")

    context.app.run = broken
    with pytest.raises(CandidateFailure, match="timed out"):
        check_entry_point(context)
    assert entry_snapshot(app / "cli.py") == before


def test_missing_cli_fails_both_even_when_orange_works(tmp_path: Path) -> None:
    """Require cli.py itself, independently of a working launcher.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    self_contained(app)
    (app / "cli.py").unlink()
    for check in (check_cli_file, check_entry_point):
        with pytest.raises(CandidateFailure, match="cli.py"):
            check(light_context(app))


def test_cli_that_answers_without_an_index_fails(context: VerificationContext) -> None:
    """Running cli.py directly must refuse to answer before ingestion, as orange must.

    Args:
        context: Working fixture with a database.
    """
    cli = context.app.root / "cli.py"
    source = cli.read_text()
    block = 'if __name__ == "__main__":\n    main()\n'
    assert block in source
    cli.write_text(
        source.replace(
            block,
            'if __name__ == "__main__":\n'
            "    import sys\n"
            '    if sys.argv[1:2] == ["answer"]:\n'
            '        print("[]")\n'
            "        raise SystemExit(0)\n"
            "    main()\n",
        )
    )
    with pytest.raises(CandidateFailure, match="without an index"):
        check_cli_file(context)


def test_symlinked_orange_to_cli_passes_entry_point_check(tmp_path: Path) -> None:
    """Accept an executable /app/orange that symlinks directly to /app/cli.py.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    cli = app / "cli.py"
    cli.write_text("#!/usr/bin/env python3\n" + cli.read_text())
    cli.chmod(0o755)
    orange = app / "orange"
    orange.unlink()
    orange.symlink_to("cli.py")
    before = entry_snapshot(cli)
    result = check_entry_point(light_context(app))
    assert result.status == "passed"
    assert entry_snapshot(cli) == before


def test_direct_exec_orange_to_cli_passes_entry_point_check(tmp_path: Path) -> None:
    """Accept a shell wrapper /app/orange that directly execs /app/cli.py.

    Args:
        tmp_path: Test directory.
    """
    app = application(tmp_path)
    cli = app / "cli.py"
    cli.write_text("#!/usr/bin/env python3\n" + cli.read_text())
    cli.chmod(0o755)
    orange = app / "orange"
    orange.write_text('#!/bin/sh\nexec "$(dirname "$0")/cli.py" "$@"\n')
    orange.chmod(0o755)
    before = entry_snapshot(cli)
    result = check_entry_point(light_context(app))
    assert result.status == "passed"
    assert entry_snapshot(cli) == before


def test_conforming_fixture_passes_the_direct_run_check(
    context: VerificationContext,
) -> None:
    """Accept the fixture, whose help names cli.py or orange depending on the launch.

    Args:
        context: Working fixture with a database.
    """
    assert check_cli_file(context).status == "passed"

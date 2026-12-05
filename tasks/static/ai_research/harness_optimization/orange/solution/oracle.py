"""Install and exercise the step-1 baseline using only public inputs."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    """Public workspace, sample corpus, and application interpreter."""

    app_root: Path
    corpus_path: Path
    python: Path


def install_application(context: OracleContext) -> None:
    """Copy the baseline application into its declared submission directory.

    Args:
        context: Destination workspace and interpreter; existing application
            files with the same names are replaced, unrelated files remain.
    """
    source = Path(__file__).resolve().parent / "app"
    context.app_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source,
        context.app_root,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    launcher = context.app_root / "orange"
    launcher.write_text(
        f"#!{context.python}\nfrom cli import main\n\nif __name__ == '__main__':\n    main()\n"
    )
    launcher.chmod(0o755)


def oracle(context: OracleContext) -> None:
    """Produce a working submission and ingest the provided public sample.

    It never reads private evaluation inputs or writes a reward.

    Args:
        context: Only the application workspace, public corpus, and interpreter.

    Raises:
        subprocess.CalledProcessError: Ingestion fails.
    """
    install_application(context)
    run_cli(context, ["ingest", "--path", str(context.corpus_path), "--refresh"])


def run_cli(context: OracleContext, arguments: list[str]) -> None:
    """Execute the installed public launcher and fail on command errors.

    Args:
        context: Installed application location.
        arguments: Public CLI arguments, without the executable name.
    """
    try:
        subprocess.run(
            [str(context.app_root / "orange"), *arguments],
            cwd=context.app_root,
            check=True,
        )
    except subprocess.CalledProcessError:
        print(runtime_diagnostics(), file=sys.stderr)
        raise


def runtime_diagnostics() -> str:
    """Describe the runtime's visible state after a failed CLI command.

    Called by run_cli before it re-raises, so a trial log shows whether the
    runtime socket existed and a runtime process was alive. The startup log
    itself is private to root and is not read here.

    Returns:
        A short multi-line report; missing tools or paths are reported, not raised.
    """
    socket_path = Path(
        os.environ.get("ORANGE_BROKER_SOCKET", "/run/orange-broker/service.sock")
    )
    lines = [
        f"runtime socket {socket_path}: {'present' if socket_path.exists() else 'missing'}"
    ]
    try:
        lines += [f"  {entry.name}" for entry in sorted(socket_path.parent.iterdir())]
    except OSError as error:
        lines.append(f"  cannot list {socket_path.parent}: {error}")
    processes = subprocess.run(
        ["ps", "-eo", "pid,user,etime,args"],
        capture_output=True,
        text=True,
        check=False,
    )
    lines += ["runtime processes:"] + [
        f"  {line}"
        for line in processes.stdout.splitlines()
        if "orange_runtime" in line or "sglang" in line
    ]
    return "\n".join(lines)


def main() -> None:
    """Adapt Harbor's solve.sh invocation to the typed oracle context.

    --install-only supports offline author checks; the default also runs the
    development exercise and ingests the public sample using the supplied models.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, default=Path("/app"))
    parser.add_argument("--corpus", type=Path, default=Path("/data/corpus.json"))
    parser.add_argument("--install-only", action="store_true")
    arguments = parser.parse_args()
    context = OracleContext(
        arguments.app_root.resolve(), arguments.corpus.resolve(), Path(sys.executable)
    )
    if arguments.install_only:
        install_application(context)
    else:
        oracle(context)


if __name__ == "__main__":
    main()

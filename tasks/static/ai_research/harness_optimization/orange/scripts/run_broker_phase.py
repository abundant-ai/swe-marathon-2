"""Run a bounded phase on the credential-free author validation VM."""

from __future__ import annotations

import argparse
import json
import os
import tarfile
import time
from pathlib import Path

import modal
from task_paths import TASK_ROOT


def collect(output: Path, implementation: str, mode: str, wait_seconds: float) -> None:
    """Recover a still-running phase after the local controller was interrupted.

    No solver process is launched or restarted. Poll the trusted result path,
    then copy the finished report and broker dispatch archive to the author host.

    Args:
        output: Controller directory with the existing sandbox identity.
        implementation: Name of the already-running implementation.
        mode: Existing phase to collect.
        wait_seconds: Bounded time to wait for its root-owned completion report.

    Raises:
        TimeoutError: The original phase has not completed by the requested deadline.
    """
    settings = json.loads((output / "worker.json").read_text())
    sandbox = modal.Sandbox.from_id(settings["sandbox_id"])
    deadline = time.monotonic() + wait_seconds
    report = f"/root/results/{implementation}-{mode}.json"
    archive = f"/root/results/{implementation}-{mode}-dispatches.tar.gz"
    while True:
        probe = sandbox.exec(
            "/opt/application/bin/python",
            "-c",
            "import pathlib,sys; sys.exit(not all(pathlib.Path(p).is_file() for p in sys.argv[1:]))",
            report,
            archive,
        )
        probe.wait()
        if probe.returncode == 0:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Existing cloud phase is still incomplete")
        time.sleep(min(10, max(0, deadline - time.monotonic())))
    sandbox.filesystem.copy_to_local(report, output / f"{implementation}-{mode}.json")
    sandbox.filesystem.copy_to_local(
        archive, output / f"{implementation}-{mode}-dispatches.tar.gz"
    )
    if mode == "questions":
        for name in ("generation.json", "generation-events.jsonl"):
            sandbox.filesystem.copy_to_local(
                f"/root/results/{implementation}-generation/{name}", output / name
            )
    print(json.dumps({"collected": implementation, "mode": mode}), flush=True)


def run(output: Path, implementation: str, mode: str, questions: Path | None) -> None:
    """Upload task runtime changes and retain phase outputs outside the sandbox.

    Args:
        output: Existing controller directory containing worker.json.
        implementation: oracle or opus.
        mode: smoke, ingest, questions, the public development workflow, or a
            read-only persistence check. resume_ingest uses the unchanged
            application append path after a documented external-service failure.
        questions: Public-shaped identity/text records; never reference answers.
    """
    history = output / "history" / str(time.time_ns())
    for suffix in ("log", "json"):
        previous = output / f"{implementation}-{mode}.{suffix}"
        if previous.exists():
            history.mkdir(parents=True, exist_ok=True)
            previous.rename(history / previous.name)
    settings = json.loads((output / "worker.json").read_text())
    sandbox = modal.Sandbox.from_id(settings["sandbox_id"])
    archive = output / "runtime-update.tar.gz"
    with tarfile.open(archive, "w:gz") as stream:
        for source, target in (
            (
                TASK_ROOT / "environment/resources/orange_runtime",
                "opt/resources/orange_runtime",
            ),
            (
                TASK_ROOT / "environment/broker/orange_broker",
                "opt/broker/orange_broker",
            ),
            (TASK_ROOT / "tests/verifier", "root/private-tests/verifier"),
            (TASK_ROOT / "common/broker-validation", "root/broker-validation"),
            (TASK_ROOT / "solution/app", "root/oracle-app"),
            (TASK_ROOT / "experiment/opus-trial100/adapted", "root/opus-app"),
        ):
            for path in source.rglob("*"):
                if (
                    path.is_file()
                    and "__pycache__" not in path.parts
                    and not any(
                        part.startswith(".") for part in path.relative_to(source).parts
                    )
                ):
                    stream.add(
                        path,
                        arcname=str(Path(target) / path.relative_to(source)),
                        recursive=False,
                    )
    sandbox.filesystem.copy_from_local(archive, "/root/runtime-update.tar.gz")
    sandbox.filesystem.copy_from_local(TASK_ROOT / "task.toml", "/root/task.toml")
    if mode == "development":
        sandbox.filesystem.copy_from_local(
            TASK_ROOT / "solution/oracle.py", "/root/oracle.py"
        )
    preparation = sandbox.exec(
        "/opt/application/bin/python",
        "-c",
        "import tarfile; tarfile.open('/root/runtime-update.tar.gz').extractall('/',filter='data')",
    )
    preparation.wait()
    if preparation.returncode:
        raise RuntimeError(preparation.stderr.read())
    if mode == "ingest":
        sandbox.filesystem.copy_from_local(
            TASK_ROOT / "tests/private/corpus.json", "/root/corpus.json"
        )
    if questions is not None:
        records = json.loads(questions.read_text())
        if any(set(record) != {"question_id", "question"} for record in records):
            raise ValueError("Only question IDs and text may enter the solver VM")
        sandbox.filesystem.copy_from_local(questions, "/root/questions.json")
    process = sandbox.exec(
        "/opt/application/bin/python",
        "/root/broker-validation/run.py",
        "--implementation",
        implementation,
        "--mode",
        mode,
        timeout=14400,
    )
    with (output / f"{implementation}-{mode}.log").open("w") as stream:
        for line in process.stdout:
            stream.write(line)
            stream.flush()
            print(line, end="", flush=True)
            if mode == "questions" and '"completed": true' in line:
                pending = output / "generation.transfer.json"
                sandbox.filesystem.copy_to_local(
                    f"/root/results/{implementation}-generation/generation.json",
                    pending,
                )
                pending.replace(output / "generation.json")
        error = process.stderr.read()
        stream.write(error)
    process.wait()
    try:
        sandbox.filesystem.copy_to_local(
            f"/root/results/{implementation}-{mode}.json",
            output / f"{implementation}-{mode}.json",
        )
        sandbox.filesystem.copy_to_local(
            f"/root/results/{implementation}-{mode}-dispatches.tar.gz",
            output / f"{implementation}-{mode}-dispatches.tar.gz",
        )
        if mode == "questions":
            for name in ("generation.json", "generation-events.jsonl"):
                sandbox.filesystem.copy_to_local(
                    f"/root/results/{implementation}-generation/{name}", output / name
                )
    finally:
        print(
            json.dumps({"exit_code": process.returncode, "stderr_tail": error[-2000:]}),
            flush=True,
        )


def main() -> None:
    """Select one author validation phase without creating an Oddish trial."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--implementation", choices=["oracle", "opus"], required=True)
    parser.add_argument(
        "--mode",
        choices=[
            "smoke",
            "ingest",
            "questions",
            "development",
            "persistence",
            "resume_ingest",
        ],
        required=True,
    )
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--collect-only", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=0)
    arguments = parser.parse_args()
    os.environ["MODAL_ENVIRONMENT"] = "testing"
    if arguments.collect_only:
        collect(
            arguments.output,
            arguments.implementation,
            arguments.mode,
            arguments.wait_seconds,
        )
    else:
        run(
            arguments.output,
            arguments.implementation,
            arguments.mode,
            arguments.questions,
        )


if __name__ == "__main__":
    main()

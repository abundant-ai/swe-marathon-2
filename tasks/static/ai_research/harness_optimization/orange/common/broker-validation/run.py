"""Exercise the shipped broker and oracle in a fresh author validation VM."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
from pathlib import Path
from typing import Any

sys.path[:0] = [
    "/opt/broker",
    "/opt/resources",
    "/root/private-tests",
    "/root/broker-validation",
]

from bridge import bridge
from orange_broker.network import install_roles
from orange_broker.preflight import validate_host
from orange_broker.service import Broker
from queue_gateway import QueueGateway
from verifier.application.client import ApplicationClient
from verifier.application.generation import generate_answers
from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.checks.test_retrieval import (
    test_bm25_behavior,
    test_embed_behavior,
    test_hybrid_behavior,
)
from verifier.checks.test_storage import test_full_corpus_persistence
from verifier.config import load_generation_config, load_scoring_config
from verifier.contracts import HeldOutCase, VerificationContext
from verifier.functional_registry import FUNCTIONAL_CHECKS


class NoJudge:
    """Make accidental private judging inside a solver VM fail explicitly."""

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Reject judging; references and credentials stay on the author host.

        Args:
            case: Unused question record.
            answer: Unused answer record.

        Raises:
            AssertionError: A generation-only phase invoked a judge.
        """
        raise AssertionError("No private judge is installed in the solver phase")


def install(source: Path) -> None:
    """Install only the chosen submission into an empty application workspace.

    Args:
        source: Oracle or saved Opus compatibility source; no questions or gold.
    """
    root = Path("/app")
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(source, root)
    for path in root.rglob("*"):
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() or path.name == "orange" else 0o644)
    root.chmod(0o755)
    (root / "orange").chmod(0o755)


def run(implementation: str, mode: str) -> None:
    """Validate real embedding/retrieval and generation through protected roles.

    Args:
        implementation: oracle or opus, selecting only the installed application.
        mode: smoke exercises reviewed retrieval cases and two question processes;
            ingest reads /root/corpus.json; questions reads /root/questions.json;
            development runs the oracle's public workflow and functional registry;
            persistence inspects the existing full index without changing it;
            resume_ingest calls the unchanged app's append path after an external
            service failure. Candidate verification never uses that author mode.
    """
    results = Path("/root/results")
    history = results / "history" / str(time.time_ns())
    for previous in (
        results / f"{implementation}-{mode}.json",
        results / f"{implementation}-{mode}-dispatches.tar.gz",
        results / f"{implementation}-generation"
        if mode == "questions"
        else results / "unused",
    ):
        if previous.exists():
            history.mkdir(parents=True, exist_ok=True)
            previous.rename(history / previous.name)
    settings = tomllib.loads(Path("/root/task.toml").read_text())["verifier"]["env"]
    services = json.loads(Path("/root/services.json").read_text())
    concurrency = int(settings["ORANGE_RUNTIME_CONCURRENCY"])
    question_timeout = float(settings["ORANGE_RUNTIME_QUESTION_TIMEOUT_SEC"])
    ingestion_timeout = float(settings["ORANGE_RUNTIME_INGEST_TIMEOUT_SEC"])
    validate_host(Path("/opt/application/bin/python"))
    servers = [
        bridge(30000, **services["embedding"]),
        bridge(8000, **services["chroma"]),
    ]
    gateway = QueueGateway(
        os.environ["AUTHOR_RELAY_TOKEN"],
        settings["ORANGE_ASSISTANT_MODEL"],
        float(settings["ORANGE_MODEL_REQUEST_TIMEOUT_SEC"]),
        int(settings["ORANGE_MODEL_MAX_BODY_BYTES"]),
    )
    install_roles(concurrency, gateway.server.server_port, "127.0.0.1", 8000)
    if mode in {"smoke", "ingest", "development"}:
        install(Path("/root") / f"{implementation}-app")
    environment = {
        "PATH": "/app:/opt/application/bin:/opt/runtime/bin:/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin",
        "PYTHONPATH": "/opt/resources",
        "ORANGE_CHROMA_HOST": "127.0.0.1",
        "ORANGE_CHROMA_PORT": "8000",
        "TIKTOKEN_CACHE_DIR": "/opt/tokenizers/tiktoken",
        "ORANGE_RUNTIME_IMPORT_PATHS": json.dumps(
            ["/opt/resources", "/opt/application/lib/python3.12/site-packages"]
        ),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        # The approved author endpoint has no response storage. This selects
        # the saved Opus implementation's existing full-transcript path.
        "ORANGE_STATELESS": "1",
    }
    broker = Broker(
        Path("/app"),
        Path("/run/orange-broker"),
        Path("/opt/application/bin/python"),
        environment,
        gateway,
        question_timeout,
        ingestion_timeout,
        concurrency,
        development=mode == "development",
    )
    client = ApplicationClient(
        Path("/app"), uid=10001, environment=environment, broker=broker
    )
    source_hashes = {
        str(path.relative_to("/app")): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in Path("/app").rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and not any(
            part in {"state", "dev", ".venv", "__pycache__"}
            or part.startswith(".verification-")
            for part in path.relative_to("/app").parts
        )
    }
    report: dict[str, Any] = {
        "implementation": implementation,
        "mode": mode,
        "started": time.time(),
        "checks": [],
        "application_sha256": source_hashes,
        "question_timeout_sec": question_timeout,
        "question_concurrency": concurrency,
    }
    try:
        if mode == "development":
            if implementation != "oracle":
                raise ValueError(
                    "The public development workflow belongs to the oracle"
                )
            stage = Path("/opt/oracle-validation")
            stage.mkdir(exist_ok=True)
            shutil.copyfile("/root/oracle.py", stage / "oracle.py")
            shutil.copytree("/root/oracle-app", stage / "app", dirs_exist_ok=True)
            for path in [stage, *stage.rglob("*")]:
                path.chmod(0o755 if path.is_dir() or path.name == "orange" else 0o644)
            for path in [Path("/app"), *Path("/app").rglob("*")]:
                os.chown(path, 10001, 10001)
            started = time.monotonic()
            subprocess.run(
                [str(broker.python), str(stage / "oracle.py")],
                check=True,
                user=10001,
                group=10001,
                extra_groups=[],
                cwd="/app",
                timeout=ingestion_timeout,
                env={
                    **environment,
                    "ORANGE_BROKER_SOCKET": str(broker.socket_path),
                    "ORANGE_RUNTIME_TIMEOUT_SEC": settings[
                        "ORANGE_RUNTIME_TIMEOUT_SEC"
                    ],
                },
            )
            report["development_seconds"] = time.monotonic() - started
            report["development_report"] = Path("/app/dev/v1/report.md").read_text()
            report["persistence_scope"] = (
                "The unchanged 2,000-record public development corpus."
            )
            context = VerificationContext(
                client,
                Path("/data/corpus.json"),
                (),
                NoJudge(),
                Path("/root/results"),
                load_scoring_config(settings),
                load_generation_config(settings),
                ingestion_timeout,
            )
            for check in FUNCTIONAL_CHECKS:
                started = time.monotonic()
                try:
                    result = check.function(context)
                    record = {
                        "name": check.name,
                        "status": result.status,
                        "detail": result.explanation,
                    }
                except Exception as exc:  # noqa: BLE001 - Preserve each independent author check failure.
                    record = {"name": check.name, "status": "failed", "error": str(exc)}
                record["seconds"] = time.monotonic() - started
                report["checks"].append(record)
                print(json.dumps(record), flush=True)
            questions = []
        elif mode == "smoke":
            context = VerificationContext(
                client,
                Path("/root/unused.json"),
                (),
                NoJudge(),
                Path("/root/results"),
                load_scoring_config(settings),
                load_generation_config(settings),
                ingestion_timeout,
            )
            for check in (
                test_bm25_behavior,
                test_embed_behavior,
                test_hybrid_behavior,
            ):
                started = time.monotonic()
                try:
                    result = check(context)
                    record = {"name": check.__name__, "status": result.status}
                except Exception as exc:  # noqa: BLE001 - Preserve each isolated phase failure in the report.
                    record = {
                        "name": check.__name__,
                        "status": "failed",
                        "error": str(exc),
                    }
                    if "missing supporting evidence" in str(exc):
                        cases = json.loads(
                            Path(
                                "/root/private-tests/verifier/checks/data/retrieval.json"
                            ).read_text()
                        )["cases"]
                        method = check.__name__.split("_")[1]
                        record["returned_evidence"] = [
                            client.probe(
                                "retrieve",
                                {
                                    "query": case["semantic_query"],
                                    "retrieval_method": method,
                                },
                            )
                            for case in cases
                        ]
                record["seconds"] = time.monotonic() - started
                report["checks"].append(record)
                print(
                    json.dumps(
                        {
                            key: value
                            for key, value in record.items()
                            if key != "returned_evidence"
                        }
                    ),
                    flush=True,
                )
            questions = [
                {
                    "question_id": 0,
                    "question": "In the February 17 Acme Dedicated incident, what immediate per-replica concurrency reduction was applied?",
                },
                {
                    "question_id": 1,
                    "question": "In the TP stress suite H100 S3 comparison, how did throughput change between runtime 1.18.4 and 1.19.0-rc2?",
                },
            ]
        elif mode == "persistence":
            context = VerificationContext(
                client,
                Path("/root/corpus.json"),
                (),
                NoJudge(),
                Path("/root/results"),
                load_scoring_config(settings),
                load_generation_config(settings),
                ingestion_timeout,
            )
            started = time.monotonic()
            result = test_full_corpus_persistence(context)
            record = {
                "name": result.requirement,
                "status": result.status,
                "detail": result.explanation,
                "seconds": time.monotonic() - started,
            }
            report["checks"].append(record)
            print(json.dumps(record), flush=True)
            questions = []
        elif mode in {"ingest", "resume_ingest"}:
            started = time.monotonic()
            # The root corpus is copied as ordinary input. No reference answers
            # or private question labels are present in the application index.
            destination = client.inputs / "corpus.json"
            shutil.copyfile("/root/corpus.json", destination)
            destination.chmod(0o644)
            refresh = ("--refresh",) if mode == "ingest" else ()
            client.cli(
                "ingest",
                "--path",
                str(destination),
                *refresh,
                timeout=ingestion_timeout,
            )
            report["ingestion_seconds"] = time.monotonic() - started
            report["refresh"] = mode == "ingest"
            questions = []
        else:
            questions = json.loads(Path("/root/questions.json").read_text())
            destination = Path(f"/root/results/{implementation}-generation")
            destination.mkdir(parents=True, exist_ok=True)
            context = VerificationContext(
                client,
                Path("/root/unused.json"),
                tuple(
                    HeldOutCase(row["question_id"], row["question"], "")
                    for row in questions
                ),
                NoJudge(),
                destination,
                load_scoring_config(settings),
                load_generation_config(settings),
                ingestion_timeout,
            )

            def returned(index: int, result: AccuracyAnswers) -> None:
                """Publish completion without exposing gold to the solver container.

                Args:
                    index: Production CLI position in the supplied question array.
                    result: Per-question records, candidate errors, and API failures.
                """
                print(
                    json.dumps(
                        {
                            "cli_question_id": index,
                            "completed": True,
                            "candidate_error": result.errors.get(index),
                            "api_failure": result.api_failures.get(index),
                        }
                    ),
                    flush=True,
                )

            answers = generate_answers(context, returned)
            report.update(
                generated=len(answers.records),
                errors=dict(answers.errors),
                api_failures=dict(answers.api_failures),
                generation_directory=str(destination),
            )
            questions = []
        if questions:
            from concurrent.futures import ThreadPoolExecutor, as_completed

            def answer(question: dict[str, Any]) -> dict[str, Any]:
                """Run one question exclusively through the production CLI adapter.

                Args:
                    question: Identity and text only, without answer or evidence IDs.

                Returns:
                    Candidate output and trusted wall-clock observations.
                """
                started = time.monotonic()
                path = client.write_json(
                    f"question-{question['question_id']}.json", [question]
                )
                output = client.inputs / f"answer-{question['question_id']}.json"
                result = client.cli(
                    "answer",
                    "--questions",
                    str(path),
                    "--output",
                    str(output),
                    timeout=question_timeout,
                )
                return {
                    "answer": client.read_json(output)[0],
                    "seconds": time.monotonic() - started,
                    "retrieval_completions": sum(
                        event.get("operation") == "retrieve"
                        and event.get("phase") == "completed"
                        for event in result.observations
                    ),
                }

            report["answers"] = []
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                pending = {
                    executor.submit(answer, question): question
                    for question in questions
                }
                for future in as_completed(pending):
                    question = pending[future]
                    try:
                        result = future.result()
                    except Exception as exc:  # noqa: BLE001 - Preserve each isolated phase failure in the report.
                        result = {
                            "question_id": question["question_id"],
                            "error": str(exc),
                            "kind": type(exc).__name__,
                        }
                    report["answers"].append(result)
                    Path("/root/results").mkdir(exist_ok=True)
                    Path(f"/root/results/{implementation}-{mode}.json").write_text(
                        json.dumps(report, indent=2)
                    )
                    print(
                        json.dumps(
                            {
                                "question_id": question["question_id"],
                                "seconds": result.get("seconds"),
                                "error": result.get("error"),
                            }
                        ),
                        flush=True,
                    )
    except BaseException as exc:
        report["phase_error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        report["finished"] = time.time()
        Path("/root/results").mkdir(exist_ok=True)
        broker.close()
        archive_path = Path(f"/root/results/{implementation}-{mode}-dispatches.tar.gz")
        pending_archive = archive_path.with_suffix(".pending")
        with tarfile.open(pending_archive, "w:gz") as archive:
            for path in broker.private.glob("command-*.json"):
                archive.add(path, arcname=path.name)
        pending_archive.replace(archive_path)
        gateway.close()
        for server in servers:
            server.shutdown()
            server.server_close()
        report_path = Path(f"/root/results/{implementation}-{mode}.json")
        pending_report = report_path.with_suffix(".pending")
        pending_report.write_text(json.dumps(report, indent=2))
        pending_report.replace(report_path)


def main() -> None:
    """Select a bounded author validation phase without launching Oddish."""
    parser = argparse.ArgumentParser(description=__doc__)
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
    arguments = parser.parse_args()
    run(arguments.implementation, arguments.mode)


if __name__ == "__main__":
    main()

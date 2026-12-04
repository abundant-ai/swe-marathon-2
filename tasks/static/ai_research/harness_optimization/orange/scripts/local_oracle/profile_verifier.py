"""Profile the real verifier on the full corpus in fresh native Mac processes.

This author-only diagnostic uses the saved oracle, Apple MPS embeddings, and
live judges. It does not establish Linux container isolation or hosted timing.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import logfire
from logfire._internal.config import get_base_url_from_token

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as local
from verifier import runner
from verifier.application.client import ApplicationClient
from verifier.checks import test_accuracy
from verifier.contracts import CheckResult, HeldOutCase, VerificationContext
from verifier.onyx import transport


class Collector(ThreadingHTTPServer):
    """Forward OTLP from loopback, keeping credentials in the author process."""

    daemon_threads = True

    def __init__(self, output: Path) -> None:
        """Bind a private local port and retain export receipts under output.

        Args:
            output: Author-owned directory for complete OTLP batches and receipts.
        """
        super().__init__(("127.0.0.1", 0), Handler)
        self.output = output
        self.lock = threading.Lock()
        self.endpoint = (
            get_base_url_from_token(os.environ["LOGFIRE_TOKEN"]).rstrip("/")
            + "/v1/traces"
        )
        self.client = httpx.Client(
            timeout=60,
            headers={
                "Authorization": os.environ["LOGFIRE_TOKEN"],
                "Content-Type": "application/x-protobuf",
            },
        )


class Handler(BaseHTTPRequestHandler):
    """Accept trace batches without forwarding caller headers or exposing secrets."""

    server: Collector

    def do_POST(self) -> None:
        """Spool a bounded batch before export; return failure so OTLP retries."""
        size = int(self.headers.get("Content-Length", "0"))
        if self.path != "/v1/traces" or not 0 < size <= 64 * 1024 * 1024:
            self.send_error(400)
            return
        payload = self.rfile.read(size)
        with (
            self.server.lock,
            (self.server.output / "all-traces.jsonl").open("a") as stream,
        ):
            stream.write(
                json.dumps({"otlp_base64": base64.b64encode(payload).decode()}) + "\n"
            )
        try:
            response = self.server.client.post(self.server.endpoint, content=payload)
            code = response.status_code
        except httpx.HTTPError:
            code = 503
        with (
            self.server.lock,
            (self.server.output / "export-receipts.jsonl").open("a") as stream,
        ):
            stream.write(
                json.dumps({"time": time.time(), "status": code, "bytes": size}) + "\n"
            )
        self.send_response(200 if 200 <= code < 300 else 503)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        """Suppress HTTP logs; export receipts record status without credentials."""


def configure_logger(endpoint: str, run_id: str) -> logfire.Logfire:
    """Send verifier spans to the local collector with a shared run identifier.

    Args:
        endpoint: Loopback OTLP trace endpoint.
        run_id: Stable identifier shared by application and verifier traces.

    Returns:
        Configured logger with local-only transport and no direct cloud credential.
    """
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    return logfire.configure(
        send_to_logfire=False,
        console=False,
        metrics=False,
        service_name="swem2-orange-local-profile",
        inspect_arguments=False,
        resource_attributes={"profile_run_id": run_id},
        additional_span_processors=[
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=endpoint, headers={}),
                schedule_delay_millis=1000,
            )
        ],
    )


@contextmanager
def timed(logger: logfire.Logfire, output: Path, stage: str) -> Iterator[None]:
    """Measure wall time and retain stage outcomes even when the verifier raises.

    Args:
        logger: Trusted controller logger.
        output: Author timing artifact directory.
        stage: Stable stage name, never a credential or raw command.

    Yields:
        Execution within a live Logfire span.
    """
    start = time.monotonic()
    status = "failed"
    with logger.span("verifier.{stage}", stage=stage):
        try:
            yield
            status = "completed"
        finally:
            record = {
                "stage": stage,
                "seconds": time.monotonic() - start,
                "status": status,
            }
            with (output / "timings.jsonl").open("a") as stream:
                stream.write(json.dumps(record) + "\n")
            print(json.dumps(record), flush=True)


def main() -> None:
    """Run all private questions using a saved oracle and explicit timing budget."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--ingestion-timeout", type=int, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    source = output / "source-app"
    shutil.copytree(
        args.source,
        source,
        ignore=shutil.ignore_patterns("state", ".verification-*", "__pycache__"),
    )
    resources = (
        local.TASK_ROOT / "experiment/local-reproduction/run-20261126/resources.json"
    )
    config = json.loads((source / "oracle-config.json").read_text())
    config["resources_path"] = str(resources)
    (source / "oracle-config.json").write_text(json.dumps(config))
    shutil.copy2(
        Path(__file__).with_name("profile_telemetry.py"),
        source / "orange_core/telemetry.py",
    )
    cases = tuple(
        HeldOutCase(
            question_id=row["question_id"],
            question=row["question"],
            reference=row["gold_answer"],
            answer_facts=tuple(row["answer_facts"]),
            question_type=row["question_type"],
            expected_doc_ids=tuple(row["expected_doc_ids"]),
        )
        for row in json.loads(
            (local.TASK_ROOT / "tests/private/cases.json").read_text()
        )
    )
    corpus = local.TASK_ROOT / "tests/private/corpus.json"
    scope = {
        "questions": len(cases),
        "corpus": str(corpus),
        "documents": len(local.open_corpus(corpus)),
        "source": str(args.source.resolve()),
        "mode": "native_mac_full_corpus_diagnostic",
        "ingestion_timeout_sec": args.ingestion_timeout,
        "limitations": [
            "No Linux container or UID isolation",
            "Apple MPS instead of CUDA",
            "Author diagnostic ingestion timeout overrides task limit",
        ],
    }
    (output / "scope.json").write_text(json.dumps(scope, indent=2))
    collector = Collector(output)
    worker = threading.Thread(target=collector.serve_forever, daemon=True)
    worker.start()
    endpoint = f"http://127.0.0.1:{collector.server_port}/v1/traces"
    logger = configure_logger(endpoint, output.name)
    logfire.instrument_pydantic_ai()
    original_environment = local.application_environment
    original_cli = ApplicationClient.cli
    original_evaluation = test_accuracy.generate_and_grade

    def environment(
        api_key: str, cache: Path, chroma: dict[str, str]
    ) -> dict[str, str]:
        """Add only collector address and run identity to the candidate environment."""
        return original_environment(api_key, cache, chroma) | {
            "ORANGE_PROFILE_ENDPOINT": endpoint,
            "ORANGE_PROFILE_RUN_ID": output.name,
        }

    def traced_cli(app: ApplicationClient, *arguments: str, **kwargs: Any) -> Any:
        """Time CLI operations while preserving all production invocation arguments."""
        with timed(logger, output, "cli." + arguments[0]):
            return original_cli(app, *arguments, **kwargs)

    async def evaluate(context: VerificationContext) -> Any:
        """Time overlapping generation and judging without imposing a batch barrier.

        Args:
            context: Real verifier context with unchanged production concurrency.

        Returns:
            CLI records and native judgments from the streaming pipeline.
        """
        with timed(logger, output, "answering_and_judging"):
            return await original_evaluation(context)

    def wrap_check(
        name: str, function: Callable[[VerificationContext], CheckResult]
    ) -> Callable[[VerificationContext], CheckResult]:
        """Wrap a registry function with timing while retaining its return contract."""

        def check(context: VerificationContext) -> CheckResult:
            """Execute one unchanged production requirement and record its duration."""
            with timed(logger, output, "check." + name):
                return function(context)

        return check

    def judge_trace(path: Path) -> logfire.Logfire:
        """Reuse the streaming logger rather than the production spool-only logger."""
        return logger

    def ingestion_timeout(settings: Any) -> int:
        """Apply the recorded author-only timeout needed for full Mac ingestion."""
        return args.ingestion_timeout

    def monitor(context: VerificationContext, stop: threading.Event) -> None:
        """Stream persisted document counts and answer progress every 30 seconds.

        Args:
            context: Fresh application and protected local database endpoint.
            stop: Set by the production runner when evaluation exits.
        """
        import chromadb
        from chromadb.config import Settings
        from chromadb.errors import ChromaError

        client = chromadb.HttpClient(
            host=context.app.environment["ORANGE_CHROMA_HOST"],
            port=int(context.app.environment["ORANGE_CHROMA_PORT"]),
            settings=Settings(anonymized_telemetry=False),
        )
        start = time.monotonic()
        while not stop.is_set():
            progress: dict[str, Any] = {
                "elapsed_seconds": time.monotonic() - start,
                "answers_completed": len(
                    list(context.app.inputs.glob("evaluation-answer-*.json"))
                ),
                "questions": len(context.cases),
            }
            for name in ("documents", "chunks"):
                try:
                    progress[name] = client.get_collection(name).count()
                except (ChromaError, httpx.HTTPError, ValueError) as exc:
                    progress[name + "_status"] = type(exc).__name__
            logger.info("verifier.progress", **progress)
            (output / "progress.json").write_text(json.dumps(progress, indent=2))
            print(json.dumps(progress), flush=True)
            stop.wait(30)

    try:
        logger.info("Full verifier profile started", **scope)
        with (
            patch.object(local, "application_environment", environment),
            patch.object(ApplicationClient, "cli", traced_cli),
            patch.object(test_accuracy, "generate_and_grade", evaluate),
            patch.object(transport, "configure_trace", judge_trace),
            patch.object(local, "load_ingestion_timeout", ingestion_timeout),
            patch.object(local, "monitor", monitor),
            patch.object(
                runner,
                "CHECKS",
                tuple(
                    replace(check, function=wrap_check(check.name, check.function))
                    for check in runner.CHECKS
                ),
            ),
            timed(logger, output, "total"),
        ):
            local.run_verifier(
                output,
                source,
                corpus,
                cases,
                os.environ["OPENAI_API_KEY"],
                local.TASK_ROOT
                / "experiment/local-reproduction/run-20261126/tokenizers",
            )
    finally:
        logfire.force_flush(timeout_millis=30000)
        collector.shutdown()
        collector.server_close()
        collector.client.close()


if __name__ == "__main__":
    main()

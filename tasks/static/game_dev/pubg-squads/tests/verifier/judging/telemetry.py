"""Keep native judge spans in the private trial artifacts, including on offline runners."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from threading import Lock

import logfire
from google.protobuf.json_format import MessageToJson
from google.protobuf.message import Error as ProtobufError
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

SERVICE = "swem2.pubg-squads.test_accuracy.jugde.visual"


class TrialSpans(SpanExporter):
    """Append complete OTLP export requests to a file only the verifier can access."""

    def __init__(self, directory: Path) -> None:
        """Open a new trace file under the attempt's private output directory.

        Args:
            directory: Existing private directory unique to this verifier attempt.
        """
        self.path = directory / "judge-spans.jsonl"
        self.path.touch(mode=0o600, exist_ok=False)
        self.lock = Lock()
        self.error: Exception | None = None

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        """Write a single protobuf JSON request and retain any storage failure.

        Args:
            spans: Finished spans delivered by the OpenTelemetry SDK.

        Returns:
            Whether the whole request was written.
        """
        with self.lock:
            try:
                line = MessageToJson(encode_spans(spans), indent=None)
                with self.path.open("a", encoding="utf-8") as output:
                    output.write(line + "\n")
            except (OSError, ValueError, TypeError, ProtobufError) as error:
                self.error = error
                return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def verify(self) -> None:
        """Flush active processors and surface any recorded export failure.

        Raises:
            RuntimeError: A span was lost or the configured processors failed to flush.
        """
        if not logfire.force_flush() or self.error is not None:
            raise RuntimeError(
                "Could not retain the trial's judge telemetry"
            ) from self.error


def configure_judging(directory: Path) -> TrialSpans:
    """Enable local trace retention and upload directly when a writer is configured.

    Args:
        directory: Private output directory for this attempt.

    Returns:
        The exporter used to verify persistence before issuing a score.
    """
    exporter = TrialSpans(directory)
    logfire.configure(
        service_name=SERVICE,
        send_to_logfire=bool(os.environ.get("LOGFIRE_TOKEN")),
        additional_span_processors=[SimpleSpanProcessor(exporter)],
        console=False,
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    return exporter

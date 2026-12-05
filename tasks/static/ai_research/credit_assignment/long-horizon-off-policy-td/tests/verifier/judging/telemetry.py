"""Keep judge spans in the private output, and send them to Logfire when a token is set."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from threading import Lock

import logfire
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

from verifier.contracts import EvaluationError

SERVICE = "swem2.long-horizon-off-policy-td"


class LocalSpans(SpanExporter):
    """Append finished spans as JSON lines to a file only the verifier can read."""

    def __init__(self, path: Path) -> None:
        """Create the trace file."""
        self.path = path
        self.path.touch(mode=0o600, exist_ok=True)
        self.lock = Lock()
        self.error: Exception | None = None

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        """Write the spans; remember any failure."""
        with self.lock:
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    for span in spans:
                        handle.write(span.to_json(indent=None) + "\n")
            except (OSError, ValueError, TypeError) as exc:
                self.error = exc
                return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def verify(self) -> None:
        """Flush and raise if any span was lost.

        Raises:
            EvaluationError: Spans could not be stored.
        """
        if not logfire.force_flush() or self.error is not None:
            raise EvaluationError("could not retain judge traces") from self.error


def configure(output: Path) -> LocalSpans:
    """Configure Logfire once for this process and instrument Pydantic AI."""
    exporter = LocalSpans(output / "judge-spans.jsonl")
    logfire.configure(service_name=SERVICE, send_to_logfire=bool(os.environ.get("LOGFIRE_TOKEN")),
                      additional_span_processors=[SimpleSpanProcessor(exporter)], console=False,
                      inspect_arguments=False)
    logfire.instrument_pydantic_ai(include_binary_content=False)
    return exporter

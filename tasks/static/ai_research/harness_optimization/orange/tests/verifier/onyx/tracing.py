"""Spool judge spans for trusted export without opening container networking."""

from __future__ import annotations

import base64
import json
import threading
from collections.abc import Sequence
from pathlib import Path

import logfire
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)


class FileExporter(SpanExporter):
    """Persist complete OTLP batches in private verifier artifacts."""

    def __init__(self, path: Path) -> None:
        """Create the trusted trace destination.

        Args:
            path: Author-owned file outside the candidate's writable workspace.
        """
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        """Save spans with original timestamps and trace IDs for later upload.

        Args:
            spans: Finished spans supplied by the OpenTelemetry processor.

        Returns:
            Success after the complete batch is persisted.
        """
        payload = base64.b64encode(encode_spans(spans).SerializeToString()).decode()
        with self.lock, self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"otlp_base64": payload}) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        """No buffers or open handles remain after each synchronous export."""


def configure_trace(path: Path) -> logfire.Logfire:
    """Configure local-only Logfire spans with no token or network exporter.

    Scrubbing is off: the spans go only to a private verifier file, and the
    default scrubber blanks any prompt that mentions words such as "auth" or
    "session", which most company documents do.

    Args:
        path: Private artifact spooled for export by the trusted author runner.

    Returns:
        Independent Logfire instance for this judge transport.
    """
    return logfire.configure(
        local=True,
        send_to_logfire=False,
        console=False,
        metrics=False,
        service_name="swem2-knowledge-work-assistant-onyx",
        inspect_arguments=False,
        scrubbing=False,
        additional_span_processors=[SimpleSpanProcessor(FileExporter(path))],
    )

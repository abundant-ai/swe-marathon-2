"""Author-only replacement for the copied oracle's telemetry transport."""

from __future__ import annotations

import os
from contextlib import AbstractContextManager
from typing import Any

import logfire
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def configure() -> None:
    """Send model, tool, ingestion and retrieval spans to the credential-free relay."""
    logfire.configure(
        send_to_logfire=False,
        console=False,
        metrics=False,
        service_name="swem2-orange-local-application",
        inspect_arguments=False,
        resource_attributes={"profile_run_id": os.environ["ORANGE_PROFILE_RUN_ID"]},
        additional_span_processors=[
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=os.environ["ORANGE_PROFILE_ENDPOINT"], headers={}
                ),
                schedule_delay_millis=1000,
            )
        ],
    )
    logfire.instrument_pydantic_ai()


def span(name: str, **attributes: Any) -> AbstractContextManager[Any]:
    """Record one oracle operation with its existing noncredential attributes.

    Args:
        name: Original oracle operation name.
        attributes: Original operation inputs and progress counters.

    Returns:
        Span context manager whose exporter only contacts the local relay.
    """
    return logfire.span(name, **attributes)


def flush() -> None:
    """Flush application telemetry before a one-question CLI process exits."""
    logfire.force_flush(timeout_millis=30000)

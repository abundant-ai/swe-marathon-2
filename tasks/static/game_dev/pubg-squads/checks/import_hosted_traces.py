"""Publish verifier-retained OpenTelemetry requests to the task's Logfire project."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path

import httpx
from google.protobuf.json_format import Parse
from logfire.query_client import LogfireQueryClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

SERVICE = "swem2.pubg-squads.test_accuracy.jugde.visual"
REGION = "https://logfire-us.pydantic.dev"
PROJECT = REGION + "/abundant/swe-marathon-2"


def publish(file: Path, receipt: Path) -> int:
    """Replay complete requests from an immutable verifier artifact with original span IDs.

    Args:
        file: Private judge-spans.jsonl downloaded from this task's verifier.
        receipt: Local checkpoint for this file. Resume after its last accepted request.

    Returns:
        The total number of accepted spans, including any previous successful batches.

    Raises:
        ValueError: The artifact, service, checkpoint, or server response is invalid.
        httpx.HTTPError: The fixed Logfire endpoint could not accept the request.
    """
    with file.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    progress = {"sha256": digest, "lines": 0, "spans": 0}
    if receipt.exists():
        progress = json.loads(receipt.read_text())
        if progress["sha256"] != digest:
            raise ValueError("Receipt belongs to a different trace artifact")
    pending = ExportTraceServiceRequest()
    last = 0
    count = 0
    with (
        file.open("rb") as source,
        httpx.Client(
            headers={
                "Authorization": os.environ["LOGFIRE_TOKEN"],
                "Content-Type": "application/x-protobuf",
            },
            timeout=40,
        ) as client,
    ):
        info = client.get(REGION + "/v1/info")
        info.raise_for_status()
        scoped = info.json()
        if (
            scoped.get("project_url", "").rstrip("/") != PROJECT
            or scoped.get("project_name") != "swe-marathon-2"
        ):
            raise ValueError("The writer belongs to a different Logfire project")
        while True:
            raw = source.readline(16 * 1024 * 1024 + 1)
            if raw:
                last += 1
                if last <= progress["lines"]:
                    continue
                if len(raw) > 16 * 1024 * 1024 or not raw.endswith(b"\n"):
                    raise ValueError(
                        f"Incomplete or oversized trace record at line {last}"
                    )
                request = Parse(raw.decode("utf-8"), ExportTraceServiceRequest())
                if not request.resource_spans:
                    raise ValueError(f"No resources at line {last}")
                for resource in request.resource_spans:
                    names = [
                        a.value.string_value
                        for a in resource.resource.attributes
                        if a.key == "service.name"
                    ]
                    if names != [SERVICE]:
                        raise ValueError(f"Unexpected service at line {last}")
                    count += sum(len(scope.spans) for scope in resource.scope_spans)
                pending.MergeFrom(request)
                if pending.ByteSize() < 512 * 1024 and last - progress["lines"] < 100:
                    continue
            if pending.resource_spans:
                response = client.post(
                    REGION + "/v1/traces", content=pending.SerializeToString()
                )
                response.raise_for_status()
                ack = ExportTraceServiceResponse.FromString(response.content)
                if ack.partial_success.rejected_spans:
                    raise ValueError(
                        f"Logfire rejected {ack.partial_success.rejected_spans} spans"
                    )
                progress.update(lines=last, spans=progress["spans"] + count)
                checkpoint = receipt.with_suffix(receipt.suffix + ".tmp")
                checkpoint.write_text(json.dumps(progress, indent=2) + "\n")
                checkpoint.replace(receipt)
                pending.Clear()
                count = 0
            if not raw:
                break
    if not progress["spans"] or progress["lines"] != last:
        raise ValueError("Artifact and checkpoint have no matching completed export")
    return progress["spans"]


def verify_export(file: Path, credential: Path, manifest: Path) -> int:
    """Read back the original span identifiers and names from the project.

    Args:
        file: Same private OTLP artifact passed to publish.
        credential: Author's project-scoped read credential outside the repository.
        manifest: Local destination for verified identifiers and span names.

    Returns:
        The number of distinct finished spans retrieved, including model calls.

    Raises:
        ValueError: The project scope, observed spans or model evidence is incomplete.
    """
    expected = {}
    earliest = None
    with file.open("rb") as source:
        for raw in source:
            request = Parse(raw.decode("utf-8"), ExportTraceServiceRequest())
            for resource in request.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        expected[(span.trace_id.hex(), span.span_id.hex())] = span.name
                        when = datetime.fromtimestamp(
                            span.start_time_unix_nano / 1e9, tz=UTC
                        )
                        earliest = min(when, earliest) if earliest else when
    if earliest is None or not any(
        name.startswith("chat ") for name in expected.values()
    ):
        raise ValueError("The artifact contains no completed judge model call")
    found = {}
    with LogfireQueryClient(credential.read_text().strip()) as reader:
        if reader.info() != {
            "organization_name": "abundant",
            "project_name": "swe-marathon-2",
        }:
            raise ValueError("The reader belongs to a different Logfire project")
        for batch in batched(sorted(expected), 100):
            # Both identifiers come from fixed-sized binary protobuf fields.
            ids = ", ".join(f"'{span}'" for _, span in batch)
            traces = ", ".join(
                f"'{trace}'" for trace in sorted({trace for trace, _ in batch})
            )
            rows = reader.query_json_rows(
                f"SELECT trace_id, span_id, span_name FROM records WHERE trace_id IN ({traces}) "
                f"AND span_id IN ({ids}) AND end_timestamp IS NOT NULL",
                min_timestamp=earliest - timedelta(seconds=1),
                limit=1000,
            )["rows"]
            found.update({(r["trace_id"], r["span_id"]): r["span_name"] for r in rows})
    if found != expected:
        missing = sum(found.get(key) != name for key, name in expected.items())
        raise ValueError(
            f"Logfire has not returned all original spans ({missing} unmatched)"
        )
    rows = [
        {"trace_id": trace, "span_id": span, "span_name": name}
        for (trace, span), name in sorted(found.items())
    ]
    manifest.write_text(json.dumps(rows, indent=2) + "\n")
    return len(found)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--read-credential", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if bool(args.read_credential) != bool(args.manifest):
        parser.error("Supply --read-credential and --manifest together")
    print(f"Accepted {publish(args.file, args.receipt)} spans.")
    if args.read_credential:
        print(
            f"Retrieved {verify_export(args.file, args.read_credential, args.manifest)} original spans."
        )

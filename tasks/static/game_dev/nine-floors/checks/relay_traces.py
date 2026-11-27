"""Publish and read back the offline verifier's original Logfire trace and span IDs."""

import argparse
import json
import os
import time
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

SERVICE = "swem2.nine-floors.test_accuracy.jugde.visual"
REGION = "https://logfire-us.pydantic.dev"


def relay(
    artifact: Path, reader_file: Path, receipt: Path, read_only: bool = False
) -> None:
    """Send original OTLP records to their project and verify every completed span.

    Args:
        artifact: Private newline-delimited OTLP requests written by this verifier.
        reader_file: Project-scoped read credential kept outside the task tree.
        receipt: File for the verified IDs, names and source fingerprint.
        read_only: Check a previously accepted export without resending its records.

    Raises:
        ValueError: Project identity, record names, server acceptance or readback differs.
    """
    import hashlib

    expected = {}
    earliest = None
    with httpx.Client(
        headers={"Authorization": os.environ["LOGFIRE_TOKEN"]}, timeout=40
    ) as client:
        info = client.get(REGION + "/v1/info")
        info.raise_for_status()
        if (
            info.json().get("project_url", "").rstrip("/")
            != REGION + "/abundant/swe-marathon-2"
        ):
            raise ValueError("Unexpected writer project")
        with artifact.open() as source:
            for rows in batched(source, 30):
                batch = ExportTraceServiceRequest()
                for row in rows:
                    request = Parse(row, ExportTraceServiceRequest())
                    for resource in request.resource_spans:
                        if [
                            a.value.string_value
                            for a in resource.resource.attributes
                            if a.key == "service.name"
                        ] != [SERVICE]:
                            raise ValueError("Unexpected verifier service")
                        for scope in resource.scope_spans:
                            for span in scope.spans:
                                expected[(span.trace_id.hex(), span.span_id.hex())] = (
                                    span.name
                                )
                                start = datetime.fromtimestamp(
                                    span.start_time_unix_nano / 1e9, tz=UTC
                                )
                                earliest = min(earliest, start) if earliest else start
                    batch.MergeFrom(request)
                if read_only:
                    continue
                response = client.post(
                    REGION + "/v1/traces",
                    content=batch.SerializeToString(),
                    headers={"Content-Type": "application/x-protobuf"},
                )
                response.raise_for_status()
                if ExportTraceServiceResponse.FromString(
                    response.content
                ).partial_success.rejected_spans:
                    raise ValueError("Logfire rejected some verifier spans")
    if earliest is None or not any(n.startswith("chat ") for n in expected.values()):
        raise ValueError("Trace artifact has no judge model calls")
    observed = {}
    with LogfireQueryClient(reader_file.read_text().strip()) as reader:
        if reader.info() != {
            "organization_name": "abundant",
            "project_name": "swe-marathon-2",
        }:
            raise ValueError("Unexpected reader project")
        for attempt in range(6):
            for group in batched(sorted(expected.keys() - observed.keys()), 80):
                ids = ",".join(f"'{span}'" for _, span in group)
                traces = ",".join(
                    f"'{trace}'" for trace in sorted({t for t, _ in group})
                )
                result = reader.query_json_rows(
                    f"SELECT trace_id, span_id, span_name FROM records WHERE trace_id IN ({traces}) AND span_id IN ({ids}) AND end_timestamp IS NOT NULL",
                    min_timestamp=earliest - timedelta(seconds=1),
                    limit=1000,
                )
                observed.update(
                    {
                        (r["trace_id"], r["span_id"]): r["span_name"]
                        for r in result["rows"]
                    }
                )
            if observed == expected:
                break
            if attempt < 5:
                time.sleep(4 * (attempt + 1))
    if observed != expected:
        raise ValueError(
            f"Original span readback incomplete: {len(observed)} of {len(expected)}"
        )
    receipt.write_text(
        json.dumps(
            {
                "service": SERVICE,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "count": len(observed),
                "spans": [
                    {"trace": k[0], "span": k[1], "name": v}
                    for k, v in sorted(observed.items())
                ],
            },
            indent=2,
        )
        + "\n"
    )
    print(f"Read back {len(observed)} original spans, including judge model calls.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("read_credential", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--read-only", action="store_true")
    args = parser.parse_args()
    relay(args.artifact, args.read_credential, args.receipt, args.read_only)

"""Upload private OTLP judge artifacts from the trusted author machine."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path

import httpx
from logfire._internal.config import get_base_url_from_token


def export_traces(path: Path) -> int:
    """Replay preserved spans without granting telemetry credentials to a task.

    Args:
        path: Downloaded verifier trace artifact or local calibration spool.

    Returns:
        Number of successfully accepted OTLP batches.

    Raises:
        HTTPStatusError: Logfire rejects an export; do not claim trace validation.
    """
    token = os.environ["LOGFIRE_TOKEN"]
    endpoint = get_base_url_from_token(token).rstrip("/") + "/v1/traces"
    count = 0
    with httpx.Client(timeout=60) as client, path.open() as stream:
        for line in stream:
            payload = base64.b64decode(json.loads(line)["otlp_base64"])
            response = client.post(
                endpoint,
                content=payload,
                headers={
                    "Authorization": token,
                    "Content-Type": "application/x-protobuf",
                },
            )
            response.raise_for_status()
            count += 1
    return count


def main() -> None:
    """Export the explicitly selected private artifact using caller credentials."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    arguments = parser.parse_args()
    print(json.dumps({"exported_batches": export_traces(arguments.path)}))


if __name__ == "__main__":
    main()

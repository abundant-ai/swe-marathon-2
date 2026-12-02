"""Verify exported judge traces with a project-scoped Logfire read credential."""

from __future__ import annotations

import argparse
import json
import os
import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from logfire.experimental.query_client import LogfireQueryClient


def read_traces(
    trace_ids: Sequence[str], base_url: str, start: datetime, end: datetime
) -> dict[str, Any]:
    """Query exact trace IDs and fail unless every requested trace is present.

    Args:
        trace_ids: Exported 32-character lowercase hexadecimal identifiers.
        base_url: Logfire region holding the authorized project.
        start: Inclusive start of the trace observation window.
        end: End of the observation window, later than start.

    Returns:
        Query rows and verified IDs, without including the read credential.

    Raises:
        ValueError: IDs or time bounds are invalid.
        RuntimeError: One or more traces were not found.
        KeyError: LOGFIRE_READ_TOKEN is missing from the author environment.
    """
    wanted = set(trace_ids)
    if not wanted or any(not re.fullmatch(r"[0-9a-f]{32}", item) for item in wanted):
        raise ValueError("Supply at least one valid trace ID")
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("Supply increasing timezone-aware time bounds")
    literals = ", ".join("'" + item + "'" for item in sorted(wanted))
    sql = (
        "SELECT trace_id, COUNT(*) AS spans FROM records WHERE trace_id IN ("
        + literals
        + ") GROUP BY trace_id"
    )
    with LogfireQueryClient(
        read_token=os.environ["LOGFIRE_READ_TOKEN"], base_url=base_url
    ) as client:
        result = client.query_json_rows(
            sql, min_timestamp=start, max_timestamp=end, limit=len(wanted)
        )
    found = {row["trace_id"] for row in result["rows"]}
    if found != wanted:
        raise RuntimeError(
            "Missing Logfire traces: " + ", ".join(sorted(wanted - found))
        )
    return {
        "verified_trace_ids": sorted(found),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "result": result,
    }


def main() -> None:
    """Read selected traces using caller credentials and save a credential-free receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace-id", action="append", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--start", type=datetime.fromisoformat, required=True)
    parser.add_argument("--end", type=datetime.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = read_traces(args.trace_id, args.base_url, args.start, args.end)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"verified_traces": len(result["verified_trace_ids"])}))


if __name__ == "__main__":
    main()

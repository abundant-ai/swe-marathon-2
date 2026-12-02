"""Check each judge result against retained project traces without fetching prompt payloads."""

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from logfire.query_client import LogfireQueryClient


def retrieve(directory: Path, credential: Path) -> int:
    """Verify project scope, calibrated decisions and the actual model and judge spans.

    Args:
        directory: Author-owned directory of live calibration decisions and golden labels.
        credential: Read-only token file held outside the repository.

    Returns:
        Count of golden decisions for which the full trace was retrieved.

    Raises:
        ValueError: The token is scoped to another project, the captured trace ids
            or decisions are inconsistent, or the observed spans are incomplete.
    """
    summary = json.loads((directory / "summary.json").read_text())
    traces: dict[str, str] = {}
    for label, result in summary.items():
        audit = json.loads((directory / f"{label}.json").read_text())
        trace = audit["trace_id"]
        if not re.fullmatch("[0-9a-f]{32}", trace) or trace in traces:
            raise ValueError(f"Invalid trace identity for {label}")
        if (
            audit["decision"]["outcome"] != result["expected"]
            or result["observed"] != result["expected"]
        ):
            raise ValueError(f"Unresolved calibration disagreement for {label}")
        traces[trace] = audit["model"]
    if not traces:
        raise ValueError("No calibration decisions to validate")
    first = min(datetime.fromtimestamp(int(t[:12], 16) / 1000, tz=UTC) for t in traces)
    literals = ", ".join(f"'{trace}'" for trace in traces)
    query = f"SELECT trace_id, span_name FROM records WHERE trace_id IN ({literals}) AND end_timestamp IS NOT NULL"
    with LogfireQueryClient(credential.read_text().strip()) as client:
        if client.info() != {
            "organization_name": "abundant",
            "project_name": "swe-marathon-2",
        }:
            raise ValueError("Unexpected Logfire project")
        rows = client.query_json_rows(
            query, min_timestamp=first.replace(minute=0, second=0, microsecond=0)
        )["rows"]
    expected = "swem2.pubg-squads.test_accuracy.jugde.visual"
    for trace, model in traces.items():
        names = {row["span_name"] for row in rows if row["trace_id"] == trace}
        if expected not in names or f"chat {model}" not in names:
            raise ValueError(f"Trace lacks a judge and model span: {trace}")
    (directory / "retrieval.json").write_text(json.dumps(rows, indent=2) + "\n")
    return len(traces)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("credential", type=Path)
    options = parser.parse_args()
    print(
        f"Verified {retrieve(options.directory, options.credential)} complete calibration traces."
    )

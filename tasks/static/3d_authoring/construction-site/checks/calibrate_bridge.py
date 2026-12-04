"""Run the production bridge image rubric with the temporary signed-in Codex judge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import logfire
from calibrate import run_stage
from crossing_judge import bridge_request
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from visual_judge import MODEL, TRACE_NAME, Spool


def review(renders: Path, references: Path, output: Path) -> None:
    """Grade one rendered bridge and retain local-only trace and input fingerprints.

    Args:
        renders: Fresh candidate snapshots from the isolated Blender process.
        references: Final trusted reference views.
        output: New author-only directory for the structured decision and local spans.
    """
    output.mkdir(parents=True, exist_ok=False)
    instance = logfire.configure(
        service_name="construction-bridge-calibration",
        send_to_logfire=False,
        console=False,
        metrics=False,
        inspect_arguments=False,
        additional_span_processors=[
            SimpleSpanProcessor(Spool(output / "judge-spans.jsonl"))
        ],
    )
    try:
        with instance.span(TRACE_NAME, phase="bridge_calibration", model=MODEL):
            tid = format(trace.get_current_span().get_span_context().trace_id, "032x")
            run_stage(bridge_request(renders, references), output, tid)
            (output / "trace.json").write_text(
                json.dumps({"trace_id": tid, "model": MODEL, "transport": "codex-cli"})
            )
    finally:
        instance.force_flush(timeout_millis=10000)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("renders", "references", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    review(args.renders, args.references, args.out)

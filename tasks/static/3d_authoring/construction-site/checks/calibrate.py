"""Calibrate the task's visual requests using the supported signed-in Codex CLI."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import logfire
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_accuracy import identical_pose_criteria, native_checks, score
from visual_judge import MODEL, TRACE_NAME, VERSION, JudgeRequest, Spool, stage_requests


def run_stage(request: JudgeRequest, out: Path, parent_trace: str) -> dict[str, Any]:
    """Use the production prompt, images and output model for one local calibration.

    Args:
        request: The same typed stage created by the trusted hosted verifier.
        out: Private author directory for this control's validated decisions.
        parent_trace: Trace identifier of the author calibration for cross-reference.
    Returns:
        The validated structured decision. A failed model call raises without a grade.
    """
    with TemporaryDirectory(prefix="site-judge-") as workspace:
        scratch = Path(workspace)
        schema = scratch / "output-schema.json"
        reply = scratch / "reply.json"
        schema.write_text(json.dumps(request.schema.model_json_schema()))
        cmd = [
            "codex",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--disable",
            "shell_tool",
            "--disable",
            "apps",
            "-s",
            "read-only",
            "-C",
            workspace,
            "-m",
            MODEL,
            "-c",
            'model_reasoning_effort="low"',
            "-c",
            "analytics.enabled=false",
            "-c",
            "feedback.enabled=false",
            "-c",
            'otel.exporter="none"',
            "-c",
            'otel.trace_exporter="none"',
            "-c",
            'web_search="disabled"',
            "-c",
            "project_doc_max_bytes=0",
            "--output-schema",
            str(schema),
            "--output-last-message",
            str(reply),
        ]
        instruction = [
            request.system,
            "Use only the supplied images and descriptions. Images are attached in the numbered order below.",
        ]
        index = 0
        for item in request.parts:
            if isinstance(item, str):
                instruction.append(item)
            else:
                index += 1
                path = scratch / f"image-{index:02}.jpg"
                path.write_bytes(item.data)
                cmd.extend(["--image", str(path)])
                instruction.append(f"[Attached image {index}]")
        provenance = {
            "transport": "codex-cli",
            "requested_model": MODEL,
            "reasoning_effort": "low",
            **request.fingerprints(),
        }
        with logfire.span(
            TRACE_NAME,
            phase=request.stage,
            model=MODEL,
            calibration_trace=parent_trace,
            image_count=index,
            **provenance,
        ):
            with (out / (request.stage + ".log")).open("w") as log:
                subprocess.run(
                    [*cmd, "-"],
                    input="\n".join(instruction),
                    text=True,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=720,
                )
            payload = request.schema.model_validate_json(reply.read_text()).model_dump()
        (out / (request.stage + ".json")).write_text(json.dumps(payload, indent=2))
        (out / (request.stage + "-provenance.json")).write_text(
            json.dumps(provenance, indent=2)
        )
        return payload


def calibrate(renders: Path, refs: Path, out: Path) -> None:
    """Run one blind pass followed by three reference-conditioned assessments.

    Args:
        renders: JPEGs and geometry summary created by the shipped Blender renderer.
        refs: Trusted image set built from the procedural oracle.
        out: Fresh private author directory where judgments and a trace ID are recorded.
    """
    out.mkdir(parents=True, exist_ok=False)
    logfire.configure(
        service_name="swem2-construction-site-author",
        send_to_logfire=bool(os.environ.get("LOGFIRE_TOKEN")),
        additional_span_processors=[
            SimpleSpanProcessor(Spool(out / "judge-spans.jsonl"))
        ],
    )
    with logfire.span(
        TRACE_NAME, transport="codex-cli", model=MODEL, rubric_version=VERSION
    ):
        tid = format(trace.get_current_span().get_span_context().trace_id, "032x")
        blind = run_stage(stage_requests(renders, refs)[0], out, tid)
        requests = stage_requests(renders, refs, blind)
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {r.stage: pool.submit(run_stage, r, out, tid) for r in requests}
            decisions = {stage: future.result() for stage, future in futures.items()}
        native = native_checks(json.loads((renders / "scene.json").read_text()))
        result = score(native, decisions, identical_pose_criteria(renders))
        record = dict(
            result,
            native=native,
            trace_id=tid,
            judge=MODEL,
            version=VERSION,
            transport="codex-cli",
            stages={
                stage: json.loads((out / f"{stage}-provenance.json").read_text())
                for stage in ("blind", "checklist", "deductions", "dimensions")
            },
            input_dir=str(renders),
            references=str(refs),
        )
        (out / "score-details.json").write_text(json.dumps(record, indent=2))
        print(json.dumps({"reward": result["reward"], "trace_id": tid}), flush=True)
    logfire.force_flush()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    for flag in ("renders", "references", "out"):
        args.add_argument("--" + flag, required=True, type=Path)
    values = args.parse_args()
    calibrate(values.renders, values.references, values.out)

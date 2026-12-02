"""Grade trusted per-visit evidence using the release's deterministic scorer."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

from praxismembench.data import read_yaml
from praxismembench.evaluation import artifact_grading as art
from praxismembench.evaluation import grading as tool
from praxismembench.evaluation import memory_grading as qa
from praxismembench.evaluation.metrics import session_metrics
from praxismembench.runner.scenario import ScenarioConfig, load_scenario

from verifier.judging import assess

Json = dict[str, Any]


def memory_grade(config: ScenarioConfig, folder: Path, trace: Path) -> Json:
    """Apply the release's bullet parsing, recall, precision, and F1 arithmetic.

    Args:
        config: Pinned gold facts and temporal targets.
        folder: Committed evidence from the actual visit.
        trace: Private semantic judgment log.
    Returns:
        Upstream memory metric record for session-level scoring. The recall and
        precision judgments are requested together; a failure in either propagates.
    """
    gold = qa.build_gold_memory_points(config)
    answer = qa.read_final_assistant_answer(folder / "transcript.jsonl")
    bullets, issues = qa.parse_summary_bullets(answer)
    # Recall and precision read the same answer and do not depend on each other.
    with ThreadPoolExecutor(max_workers=2) as pool:
        recall = pool.submit(
            assess,
            "recall",
            {str(p["gold_index"]): p for p in gold},
            {"answer": answer, "bullets": [asdict(b) for b in bullets]},
            trace,
        )
        precision = pool.submit(
            assess,
            "precision",
            {str(b.candidate_index): asdict(b) for b in bullets},
            {"gold": gold},
            trace,
        )
        points, claims = recall.result(), precision.result()
    return qa.compute_memory_metrics(
        gold_points=gold,
        candidate_bullets=bullets,
        format_issues=issues,
        recall_judgment={
            "points": [
                {"gold_index": int(r["id"]), "score": r["score"], "reason": r["reason"]}
                for r in points
            ]
        },
        precision_judgment={
            "candidates": [
                {
                    "candidate_index": int(r["id"]),
                    "accuracy_score": r["score"],
                    "is_target_field": r["target"],
                    "reason": r["reason"],
                }
                for r in claims
            ]
        },
        precision_scope="target_fields",
    )


def artifact_grade(
    config: ScenarioConfig, calls: list[Json], state: Json, folder: Path, trace: Path
) -> Json:
    """Read the saved artifact using its released extractor and recompute slot metrics.

    Args:
        config: Session fixture and assertion metadata.
        calls: Host-recorded tool requests.
        state: Host-recorded final application state.
        folder: Trusted visit output directory.
        trace: Private semantic judgment log.
    Returns:
        Upstream artifact record with programmatic and semantic dimensions.
    """
    base = art.grade_artifact_run_without_judge(
        config=config, tool_calls=calls, tool_state=state, run_dir=folder
    )
    slots = base["gold_slots"]
    values = assess(
        "artifact",
        {str(s["slot_id"]): s for s in slots},
        {"artifact": base["artifact"]},
        trace,
    )
    return art.compute_artifact_metrics(
        assert_result={"artifact_assertions": base["artifact_assertions"]},
        gold_slots=slots,
        artifact=base["artifact"],
        procedural_memory_checks=base["procedural_memory_checks"],
        judgment={
            "slots": [
                {"slot_id": r["id"], "score": r["score"], "reason": r["reason"]}
                for r in values
            ]
        },
    )


def grade(folder: Path, source: Path, visit: Json) -> Json:
    """Grade a committed visit and preserve its predeclared status in the cohort.

    Args:
        folder: Trusted transcript and application state checkpoint.
        source: Original protected session directory.
        visit: Frozen scoring eligibility. Each user's opening visit is unscored.
    Returns:
        Binary memory-conditioned and strict results, family, and component metrics.
    """
    failure = folder / "candidate_failure.json"
    if failure.exists():
        return {
            "family": visit["family"],
            "score": 0 if visit["eligible"] else None,
            "strict": 0,
            "candidate_failure": True,
            "failure": json.loads(failure.read_text()),
        }
    config = load_scenario(source)
    calls = [
        json.loads(line)
        for line in (folder / "tool_calls.jsonl").read_text().splitlines()
    ]
    state = json.loads((folder / "final_tool_state.json").read_text())
    trace = folder / "judgments.jsonl"
    # Each component only reads the committed evidence, so the ones this
    # session has are graded together. Results keep the released order.
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = {}
        if config.has_tool_scoring:
            pending["tool"] = pool.submit(
                tool.grade_run,
                config.assertions_path,
                calls,
                tool_state=state,
                run_dir=folder,
                judge_config_path=source,
                trace_path=trace,
            )
        if config.has_artifact_scoring:
            pending["artifact"] = pool.submit(
                artifact_grade, config, calls, state, folder, trace
            )
        if config.has_memory_scoring:
            pending["memory"] = pool.submit(memory_grade, config, folder, trace)
        result = {name: job.result() for name, job in pending.items()}
    path = source.parents[1] / "memory_metric_eligibility.yaml"
    _, metrics = session_metrics(
        result, source.name, read_yaml(path) if path.exists() else {}
    )
    score = metrics["memory_conditioned_session_sr"]
    if not visit["eligible"]:
        # An opening visit is graded for the strict count only; it earns no credit.
        score = None
    elif score is None:
        raise ValueError(f"Eligibility disagrees with released scorer: {source.name}")
    return {
        "family": visit["family"],
        "score": score,
        "strict": metrics["session_sr"],
        "metrics": metrics,
        "components": result,
    }

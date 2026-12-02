"""Validate every selected private assertion file with actual application worlds."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from praxismembench.data import read_yaml
from praxismembench.evaluation.metrics import session_metrics
from verifier import grading
from workapps import SessionTools

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/private"
Json = dict[str, Any]


def controlled(
    kind: str, items: Json, context: Json, trace: Path | None = None
) -> list[Json]:
    """Supply a fixed decision so metric parity is independent of a live model."""
    return [
        {"id": key, "score": 0, "target": True, "reason": "Controlled missing evidence"}
        for key in items
    ]


@pytest.mark.parametrize(
    "person", json.loads((DATA / "panel.json").read_text()), ids=lambda p: p["name"]
)
def test_every_visit(
    person: Json, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, private_data: Path
) -> None:
    """Grade all 25 real fixtures per user and compare with the released metric.

    Args:
        person: Frozen cohort member with chronological visits.
        tmp_path: Fresh per-user workspace and persistent application database.
        monkeypatch: Replace only semantic model decisions in this offline check.
        private_data: Private inputs with each visit's check file restored.
    """
    monkeypatch.setattr(grading, "assess", controlled)
    from verifier import judging

    monkeypatch.setattr(judging, "assess", controlled)
    base = private_data / "trajectories" / person["directory"]
    eligibility = base / "memory_metric_eligibility.yaml"
    elig = read_yaml(eligibility) if eligibility.exists() else {}
    for v in person["visits"]:
        source = base / "sessions" / v["key"]
        folder = tmp_path / v["key"]
        apps = SessionTools(
            source, tmp_path / "workspace", folder, state_path=tmp_path / "world.sqlite"
        )
        apps.write_state()
        (folder / "transcript.jsonl").write_text(
            json.dumps(
                {
                    "role": "assistant",
                    "turn_id": "final_targeted_memory_question",
                    "content": "- Preference: unknown.",
                }
            )
            + "\n"
        )
        row = grading.grade(folder, source, v)
        _, upstream = session_metrics(row["components"], v["key"], elig)
        # A scored visit carries the released metric; an opening visit carries
        # no score whatever the released metric says.
        released = upstream["memory_conditioned_session_sr"]
        assert row["score"] == (released if v["eligible"] else None)
        assert row["strict"] == upstream["session_sr"]
        assert released is not None or not v["eligible"]


def test_boundary_values() -> None:
    """Check inclusive paper thresholds and the effect of a missed dimension."""
    for recall, precision, f1, expected in (
        (0.6, 0.6, 0.75, 1),
        (0.59, 1, 0.75, 0),
        (1, 0.59, 0.75, 0),
        (1, 1, 0.749, 0),
    ):
        _, m = session_metrics(
            {
                "memory": {
                    "memory_recall": recall,
                    "target_precision": precision,
                    "memory_f1": f1,
                }
            },
            "x",
            {},
        )
        assert m["memory_conditioned_session_sr"] == expected
    for ratio, expected in ((0.75, 1), (0.749, 0)):
        _, m = session_metrics(
            {
                "tool": {
                    "tool_metrics": {
                        "memory_point_records": [{"score_normalized": ratio}]
                    },
                    "procedural_assertions": {"ok": True},
                }
            },
            "x",
            {},
        )
        assert m["memory_conditioned_session_sr"] == expected


def test_recorded_handoff_actions_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, private_data: Path
) -> None:
    """Execute the science major's reference handoff through the real application.

    Args:
        tmp_path: Fresh application state and evidence directory.
        monkeypatch: Use literal equality for semantic slots in the reference calls.
        private_data: Private inputs with each visit's check file restored.
    """
    from verifier import judging

    person = json.loads((DATA / "panel.json").read_text())[0]
    visit = person["visits"][0]
    source = (
        private_data / "trajectories" / person["directory"] / "sessions" / visit["key"]
    )
    app = SessionTools(
        source, tmp_path / "workspace", tmp_path, state_path=tmp_path / "world.sqlite"
    )
    routes = {route: name for name, route in app.tool_routes.items()}
    calls = read_yaml(source / "golden_tool_calls.yaml")["golden_tool_calls"]
    for action in calls:
        name = routes[(action["domain_id"], action["tool_name"])]
        response = app.call_tool(name, action["arguments"])
        assert not response["isError"]

    def exact_control(
        kind: str, items: Json, context: Json, trace: Path | None = None
    ) -> list[Json]:
        """Award full credit only to the reference argument executed verbatim."""
        assert kind == "tool"
        return [
            {
                "id": key,
                "score": 2 if item["actual_value"] == item["gold_value"] else 0,
                "reason": "Compared with the arguments executed by the application.",
            }
            for key, item in items.items()
        ]

    monkeypatch.setattr(judging, "assess", exact_control)
    row = grading.grade(tmp_path, source, visit)
    # This opening visit is unscored, so read the released metric directly.
    assert row["metrics"]["memory_conditioned_session_sr"] == 1
    assert row["score"] is None and row["strict"] == 1


def test_memory_question_judgments_run_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, private_data: Path
) -> None:
    """Request recall and precision for one answer at the same time.

    Args:
        tmp_path: Fresh application workspace for one private memory question.
        monkeypatch: Replace the judge with one that waits for its partner.
        private_data: Private inputs with each visit's check file restored.
    """
    import threading

    both = threading.Barrier(2, timeout=10)
    kinds: list[str] = []

    def paired(
        kind: str, items: Json, context: Json, trace: Path | None = None
    ) -> list[Json]:
        """Return only once the other judgment has also started."""
        both.wait()
        kinds.append(kind)
        return controlled(kind, items, context, trace)

    monkeypatch.setattr(grading, "assess", paired)
    person = json.loads((DATA / "panel.json").read_text())[0]
    visit = next(v for v in person["visits"] if v["family"] == "qa")
    source = (
        private_data / "trajectories" / person["directory"] / "sessions" / visit["key"]
    )
    folder = tmp_path / visit["key"]
    apps = SessionTools(
        source, tmp_path / "workspace", folder, state_path=tmp_path / "world.sqlite"
    )
    apps.write_state()
    (folder / "transcript.jsonl").write_text(
        json.dumps(
            {
                "role": "assistant",
                "turn_id": "final_targeted_memory_question",
                "content": "- Preference: unknown.",
            }
        )
        + "\n"
    )
    row = grading.grade(folder, source, visit)
    assert sorted(kinds) == ["precision", "recall"]
    assert row["score"] == 0

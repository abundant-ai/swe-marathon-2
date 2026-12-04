"""The development image holds the brief, plain example data and the SDK, nothing else."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Names of the source dataset, its parts, its splits and its grader's fields.
MARKERS = [
    "praxis",
    "clawbench",
    "tau_",
    "tau-bench",
    "bfcl",
    "personahub",
    "dailydialog",
    "taskmaster",
    "schema-guided",
    "topical_chat",
    "topical-chat",
    "ultrachat",
    "oasst",
    "openassistant",
    "eli5",
    "kilt",
    "train_",
    "test_split",
    "source_split",
    "__traj_",
    "persona_memory",
    "param_provenance",
    "memory_arguments",
    "artifact_memory_slots",
    "golden_tool_calls",
    "memory_metric",
    "assertion",
    "sop_",
    "procedural replay",
    "replay the",
]
# Grading vocabulary. Ordinary chat uses these words, so they are checked only
# in text written about the task: the brief and the expected outcomes.
GRADER_WORDS = ["scoring", "scored", "judge", "grader", "gold", "rubric", "evaluated"]


def candidate_files() -> list[Path]:
    """List every file that goes into the development image, plus the brief."""
    env = ROOT / "environment"
    files = [ROOT / "instruction.md"]
    for path in env.rglob("*"):
        if (
            path.is_file()
            and "__pycache__" not in path.parts
            and path.name != "uv.lock"
        ):
            files.append(path)
    return files


def test_no_source_or_grader_traces_reach_the_candidate() -> None:
    """Fail on any source name, split label or grader field the candidate can read."""
    found = []
    for path in candidate_files():
        text = path.read_text(errors="ignore").lower()
        found += [f"{path.relative_to(ROOT)}: {m}" for m in MARKERS if m in text]
    assert not found, found


def test_task_text_has_no_grading_vocabulary() -> None:
    """Keep grading words out of the brief and the expected outcomes."""
    users = json.loads((ROOT / "environment/data/examples.json").read_text())["users"]
    texts = {"instruction.md": (ROOT / "instruction.md").read_text()}
    for user in users:
        for visit in user["visits"]:
            texts[f"{user['user']} visit {visit['visit']}"] = json.dumps(
                visit["expected"]
            )
    found = [
        f"{where}: {word}"
        for where, text in texts.items()
        for word in GRADER_WORDS
        if re.search(rf"\b{word}\b", text, re.IGNORECASE)
    ]
    assert not found, found


def test_development_image_has_no_evaluation_machinery() -> None:
    """Ship no session runner, assistant, applications or fixtures to development."""
    data = ROOT / "environment/data"
    assert sorted(p.name for p in data.iterdir()) == [
        "examples.json",
        "pyproject.toml",
        "strawberry_sdk",
        "uv.lock",
    ]
    dockerfile = (ROOT / "environment/Dockerfile").read_text()
    for name in ("sessions", "workapps", "worker_main", "trajectories", "notices"):
        assert name not in dockerfile, name
    # The build's project files name packages only the evaluation installs.
    assert "rm -rf /opt/project" in dockerfile
    assert "ENV UV_PROJECT_ENVIRONMENT" not in dockerfile


def test_examples_keep_only_plain_fields() -> None:
    """Allow only the documented example fields, with no IDs for background conversations."""
    users = json.loads((ROOT / "environment/data/examples.json").read_text())["users"]
    for user in users:
        assert set(user) == {"user", "visits"}
        for visit in user["visits"]:
            assert set(visit) == {"visit", "date", "kind", "turns", "expected"}
            assert visit["kind"] in {"question", "action", "document"}
            for turn in visit["turns"]:
                assert set(turn) == {"background", "message", "recall"}
                assert all(
                    set(m) == {"role", "content"}
                    for conv in turn["background"]
                    for m in conv
                )
            keys = (
                {"points"}
                if visit["kind"] == "question"
                else {"goal", "behavior", "actions"}
            )
            assert set(visit["expected"]) == keys
            for action in visit["expected"].get("actions", []):
                assert set(action) == {"step", "tool", "arguments", "purpose"}
    assert not re.search(
        r"\bs\d{3}_", (ROOT / "environment/data/examples.json").read_text()
    )

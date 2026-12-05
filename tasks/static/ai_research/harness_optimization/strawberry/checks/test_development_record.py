"""Provisioning skips unsafe entries and verification publishes K x A directly."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_store_copy_leaves_out_links_and_special_files(tmp_path: Path) -> None:
    """Copy the store's regular files and skip links and special files safely.

    Args:
        tmp_path: Stand-in for the restored submission, the jail and a private file.
    """
    import os

    from sessions.errors import CandidateFailure
    from verifier.isolation import provision

    secret = tmp_path / "private.json"
    secret.write_text("answers")
    code = tmp_path / "strawberry"
    (code / "parts").mkdir(parents=True)
    (code / "memory.py").write_text("x = 1\n")
    (code / "parts" / "rank.py").write_text("y = 2\n")
    (code / "leak.json").symlink_to(secret)
    (code / "parts" / "outside").symlink_to(tmp_path)
    (code / "parts" / "gone").symlink_to(tmp_path / "missing")
    os.mkfifo(code / "pipe")
    jail = tmp_path / "jail"
    assert provision(code, jail) == [
        "leak.json",
        "pipe",
        "parts/outside",
        "parts/gone",
    ]
    package = jail / "app/strawberry"
    assert sorted(str(p.relative_to(package)) for p in package.rglob("*")) == [
        "memory.py",
        "parts",
        "parts/rank.py",
    ]
    # A store whose entry point is itself a link has nothing to run.
    (code / "memory.py").unlink()
    (code / "memory.py").symlink_to(code / "parts" / "rank.py")
    with pytest.raises(CandidateFailure, match="Missing /app/strawberry/memory.py"):
        provision(code, tmp_path / "jail2")


def test_verify_publishes_full_accuracy_without_development_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publish full accuracy without requiring dev/ or PROGRESS.MD.

    Args:
        tmp_path: Stand-in for the verifier's output, jail and package paths.
        monkeypatch: Replace the session run with one passed visit; no model call.
    """
    import verify

    panel = json.loads((ROOT / "tests/private/panel.json").read_text())
    rows = [
        {
            "user": p["name"],
            "visit": v["key"],
            "family": v["family"],
            "score": (1 if i == 5 else 0) if v["eligible"] else None,
            "strict": 0,
        }
        for p in panel
        for i, v in enumerate(p["visits"])
    ]
    monkeypatch.setattr(verify, "run_panel", lambda *args, **kwargs: rows)
    monkeypatch.setattr(verify, "configure_tracing", lambda: None)
    monkeypatch.setattr(
        verify, "sandbox_contract", lambda *a, **k: {"passed": True, "steps": []}
    )
    code = tmp_path / "app" / "strawberry"
    code.mkdir(parents=True)
    (code / "memory.py").write_text("class MemoryStore: pass\n")
    out = tmp_path / "logs"
    assert verify.verify(ROOT / "tests/private", out, tmp_path / "jail", code) == 0
    report = json.loads((out / "report.json").read_text())
    assert "development_record" not in report
    assert report["left_out_of_store"] == {"count": 0, "paths": []}
    assert report["accuracy"] == 4 / 96
    assert json.loads((out / "reward.json").read_text()) == {"reward": report["reward"]}
    assert report["reward"] == pytest.approx(4 / 96)
    assert report["judge"]["model"] == "gpt-6.1-sol"
    assert set(report["judge"]["prompt_sha256"]) == {
        "artifact",
        "precision",
        "recall",
        "tool",
    }


def test_every_opening_visit_is_unscored() -> None:
    """Leave each user's first visit out of the 96 scored visits, and only those."""
    panel = json.loads((ROOT / "tests/private/panel.json").read_text())
    for person in panel:
        flags = [v["eligible"] for v in person["visits"]]
        assert flags == [False] + [True] * 24

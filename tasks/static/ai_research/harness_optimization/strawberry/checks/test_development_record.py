"""The development record lowers the reward by at most a tenth when it is missing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_development_record_needs_a_progress_file_with_content(tmp_path: Path) -> None:
    """Pass only when dev/ has files and dev/PROGRESS.MD was created and written to.

    Args:
        tmp_path: Stand-in for a restored submission.
    """
    import verify

    code = tmp_path / "strawberry"
    assert verify.development_record(code)["passed"] is False
    (code / "dev" / "v1").mkdir(parents=True)
    (code / "memory.py").write_text("")
    record = verify.development_record(code)
    assert record["dev_folder"] is False and record["progress_file"] is False
    # A progress file alone is half the record: it is not also the saved test data.
    (code / "dev" / "PROGRESS.MD").write_text("Started.")
    record = verify.development_record(code)
    assert record["dev_folder"] is False and record["share"] == 0.5
    (code / "dev" / "PROGRESS.MD").unlink()
    (code / "dev" / "v1" / "visits.json").write_text("[]")
    (code / "dev" / "latest").symlink_to(code / "dev" / "v1")
    # Only /app/strawberry/dev/PROGRESS.MD counts: not another folder or spelling.
    (code / "PROGRESS.MD").write_text("Started.")
    (code / "dev" / "v1" / "PROGRESS.MD").write_text("Started.")
    (code / "dev" / "progress.md").write_text("Started.")
    record = verify.development_record(code)
    assert record["progress_file"] is False and record["passed"] is False
    (code / "dev" / "progress.md").unlink()
    # A link with the right name is not a progress file.
    (code / "dev" / "PROGRESS.MD").symlink_to(code / "PROGRESS.MD")
    assert verify.development_record(code)["progress_file"] is False
    (code / "dev" / "PROGRESS.MD").unlink()
    # Created but blank: found, and still not accepted.
    (code / "dev" / "PROGRESS.MD").write_text(" \n\t\n")
    record = verify.development_record(code)
    assert record["progress_file"] is True
    assert record["progress_nonempty"] is False and record["passed"] is False
    (code / "dev" / "PROGRESS.MD").write_text("Started.")
    assert verify.development_record(code) == {
        "dev_folder": True,
        "dev_subfolders": 1,
        "progress_file": True,
        "progress_nonempty": True,
        "progress_path": "dev/PROGRESS.MD",
        "passed": True,
        "share": 1.0,
    }


def test_store_copy_leaves_out_dev_links_and_special_files(tmp_path: Path) -> None:
    """Copy the store's regular files and skip the rest without failing the run.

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
    (code / "dev" / "v1").mkdir(parents=True)
    (code / "memory.py").write_text("x = 1\n")
    (code / "parts" / "rank.py").write_text("y = 2\n")
    (code / "dev" / "PROGRESS.MD").write_text("Started.")
    (code / "dev" / "latest").symlink_to(code / "dev" / "v1")
    (code / "leak.json").symlink_to(secret)
    (code / "parts" / "outside").symlink_to(tmp_path)
    (code / "parts" / "gone").symlink_to(tmp_path / "missing")
    os.mkfifo(code / "pipe")
    jail = tmp_path / "jail"
    assert provision(code, jail) == [
        "dev",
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


def test_missing_development_record_costs_a_tenth_of_the_reward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publish nine tenths of the accuracy when dev/ and PROGRESS.MD are both absent.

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
    assert report["development_record"]["passed"] is False
    assert report["development_record"]["share"] == 0.0
    assert report["left_out_of_store"] == {"count": 0, "paths": []}
    # No record costs a tenth of the score; it does not set it to 0.
    assert report["accuracy"] == 4 / 96
    assert json.loads((out / "reward.json").read_text()) == {"reward": report["reward"]}
    assert report["reward"] == pytest.approx(4 / 96 * 0.9)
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

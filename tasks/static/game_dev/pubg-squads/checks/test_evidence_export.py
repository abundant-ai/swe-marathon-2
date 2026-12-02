"""Regression for the Modal directory download that lost trial 187's result."""

import json
import os
import tarfile
from pathlib import Path

from verifier.evidence_export import export_evidence


def test_oversized_capture_does_not_hide_grade(tmp_path: Path) -> None:
    """Round-trip a bounded Harbor-style tar with the original cited bytes.

    Args:
        tmp_path: Separate verifier scratch, published evidence and download locations.
    """
    scratch = tmp_path / "scratch"
    room = scratch / "bodies.reach-room"
    room.mkdir(parents=True)
    output = tmp_path / "verifier"
    attempt = output / "attempt-example"
    attempt.mkdir(parents=True)
    oversized = room / "capture.bin"
    with oversized.open("wb") as out:
        out.truncate(7_674_063_587)
    shot = os.urandom(4096)
    (room / "shot.png").write_bytes(shot)
    (scratch / "progress.json").write_text('{"unattempted":[]}')
    (scratch / "judge-spans.jsonl").write_text('{"trace":"complete"}\n')
    export_evidence(scratch, attempt, {"bodies.reach-room/shot.png"}, budget=32768)
    (output / "reward.txt").write_text("0.75")
    archive = tmp_path / "download.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(output, arcname="verifier")
    restored = tmp_path / "restored"
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(restored, filter="data")
    restored_attempt = restored / "verifier" / attempt.name
    assert archive.stat().st_size < 32768
    assert (restored / "verifier/reward.txt").read_text() == "0.75"
    assert (restored_attempt / "bodies.reach-room/shot.png").read_bytes() == shot
    assert (restored_attempt / "judge-spans.jsonl").read_bytes() == (
        scratch / "judge-spans.jsonl"
    ).read_bytes()
    assert json.loads((restored_attempt / "export-index.json").read_text())[
        "omitted_files_and_bytes_by_room"
    ] == {"bodies.reach-room": [1, 7_674_063_587]}

"""The alert kit on reduced traces of the reference game (kept in the private set, so this skips
without it): the census's real boxes and the police's real dispatch timing pin the readers to
what a game sends, not to what a hand-made frame assumes."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from qakit import alert, expect, play

FIX = Path(__file__).resolve().parent.parent / "tests" / "private" / "fixtures"
pytestmark = pytest.mark.skipif(not FIX.is_dir(), reason="the private set is not here")


def frames_of(name: str) -> list[dict]:
    with gzip.open(FIX / name, "rt") as f:
        f.readline()
        return [json.loads(line)["f"] for line in f if line.strip()]


def as_run(play_file: str, trace: str) -> tuple[play.Play, play.RunRecord]:
    """The play as it was run and its run, marks placed as the runner placed them."""
    pl = play.load_play(FIX / play_file)
    run = play.RunRecord(index=0, pace_ms=0)
    run.frames = frames_of(trace)
    last = {}
    for k, fr in enumerate(run.frames):
        last[int(fr.get("_step", -1))] = k
    for i, step in enumerate(pl.steps):
        if "mark" in step:
            before = [k for s, k in last.items() if s < i]
            run.marks[step["mark"]] = max(before) if before else 0
    return pl, run


def judge(pl: play.Play, run: play.RunRecord, check: str, args: dict) -> expect.Outcome:
    raw = dict(pl.raw, expect=[{"id": "e", "check": check, "args": args}])
    rec = play.PlayRecord(play.parse_play(raw), [run], 0.0)
    return expect.check_play(rec)[0]


def test_police_origin_on_the_escape_trace() -> None:
    """B-1 on real data: the reference dispatches its cars in the very tick the level rises,
    about 111 m off and out of view; each escape's response is judged, and holds."""
    pl, run = as_run(
        "alert.escape.hide.as-run.json", "alert.escape.hide.reduced.jsonl.gz"
    )
    for part in ("0", "1"):
        o = judge(
            pl, run, "police_origin", {"from": f"crime_{part}", "to": f"waited_{part}"}
        )
        assert o.ok is True, o.note
        assert o.measured["new_units"] >= 1


def test_escape_and_honesty_on_the_escape_trace() -> None:
    pl, run = as_run(
        "alert.escape.hide.as-run.json", "alert.escape.hide.reduced.jsonl.gz"
    )
    rec = play.PlayRecord(pl, [run], 0.0)
    got = {o.id: o for o in expect.check_play(rec)}
    assert (
        got["escape_from_crime"].ok is True
        and got["escape_from_crime"].measured["dropped_after_s"] == 20.0
    )
    assert got["honest"].ok is True


def test_roadblock_share_on_the_roadblock_trace() -> None:
    """The reference's two cars across e_34_44 cover 67.6% of its 14 m (an independent
    recomputation from their boxes gives 9.46 m): box_of, vehicle_box and on_road on real data."""
    frames = frames_of("alert.roadblock.arterial.slice.jsonl.gz")
    raw = json.loads((FIX / "alert.roadblock.arterial.as-run.json").read_text())
    args = dict(next(e for e in raw["expect"] if e["id"] == "roadblock")["args"])
    args.update({"from": "a", "to": "b"})
    run = play.RunRecord(index=0, pace_ms=0)
    run.frames = frames
    run.marks = {"a": 0, "b": len(frames) - 1}
    pl = play.parse_play(dict(raw, expect=[]))
    o = judge(pl, run, "roadblock", args)
    assert o.measured.get("road") == "e_34_44"
    assert set(o.measured.get("vehicles", [])) == {223, 226}
    assert abs(o.measured["share"] - 0.676) <= 0.002
    assert alert.on_road(raw["shared"]["roads"], -28.5, 48.0)[0]["id"] == "e_34_44"

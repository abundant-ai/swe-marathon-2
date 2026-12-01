"""qa run --build (an installed build through its launcher) and observations.

The pure parts run without Godot. The last check (marked godot, CC_GODOT_CHECKS=1) plays the
self-test project once as a project and once through a launcher, as an installed build is
played, and expects the same measurements and the same traces.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import random
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from qakit import cli, expect
from qakit.prepare import prepare
from qakit.procs import Limits
from qakit.session import GameSpec, engine_argv
from test_play_and_expect import record

TASK = Path(__file__).resolve().parent.parent
QA = TASK / "common/kit/qa"


def test_engine_argv_of_an_installed_build_has_no_project() -> None:
    """A build's launcher gets the engine flags and the game's arguments, never --path."""
    spec = GameSpec(None, ("--role=solo",), "/opt/merrow-x/merrow-x", "lockstep")
    assert engine_argv(spec) == [
        "/opt/merrow-x/merrow-x", "--headless", "--fixed-fps", "60", "--", "--role=solo",
    ]  # fmt: skip
    proj = GameSpec(Path("/tmp/game"), ("--role=solo",), "/opt/godot", "realtime")
    argv = engine_argv(proj)
    assert argv[argv.index("--path") + 1].endswith("game") and argv[-2:] == [
        "--",
        "--role=solo",
    ]


def launcher(folder: Path, name: str, body: str = "exit 0") -> Path:
    """An executable launcher script named merrow-NAME in folder."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"merrow-{name}"
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_build_launcher_is_found_in_qa_builds_and_on_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """$QA_BUILDS first, then the PATH; odd names and missing builds are refused."""
    a = launcher(tmp_path / "a", "1.4")
    b = launcher(tmp_path / "b", "1.4")
    monkeypatch.setenv("QA_BUILDS", str(tmp_path / "a"))
    monkeypatch.setenv("PATH", f"{tmp_path / 'b'}{os.pathsep}{os.environ['PATH']}")
    assert cli.build_launcher("1.4") == a.resolve()
    monkeypatch.delenv("QA_BUILDS")
    assert cli.build_launcher("1.4") == b.resolve()
    for bad in ("../x", "1.4 --script", "", "x/y"):
        with pytest.raises(FileNotFoundError):
            cli.build_launcher(bad)
    with pytest.raises(FileNotFoundError, match="no installed build 9.9"):
        cli.build_launcher("9.9")


def test_opened_fills_open_bounds_only() -> None:
    """Null minimums and maximums (and tolerances) become open; other nulls stay null."""
    got = expect.opened(
        {"from": "a", "min_s": None, "max_s": None, "tol": None, "kmh_tol": None,
         "equals": None, "kmh": 60.0, "dry": {"min_ratio": None}, "lst": [{"max_m": None}]}
    )  # fmt: skip
    assert got["min_s"] == -math.inf and got["max_s"] == math.inf
    assert got["tol"] == math.inf and got["kmh_tol"] == math.inf
    assert got["equals"] is None and got["kmh"] == 60.0 and got["from"] == "a"
    assert got["dry"]["min_ratio"] == -math.inf and got["lst"][0]["max_m"] == math.inf


def test_observe_reports_what_was_measured_without_a_verdict() -> None:
    """An observe expectation with open bounds measures as usual; a broken one says so."""
    frames = [
        {
            "t": 10,
            "census": [{"id": 9, "k": "player", "a": "x", "f": "c", "p": [0, 0, 0]}],
        },
        {
            "t": 11,
            "census": [{"id": 9, "k": "player", "a": "x", "f": "c", "p": [3, 0, 4]}],
        },
    ]
    exp = [
        {"id": "o", "check": "moved", "kind": "observe",
         "args": {"from": "b", "to": "a", "min_m": None, "max_m": None}},
        {"id": "x", "check": "moved", "kind": "observe", "args": {}},
    ]  # fmt: skip
    out = expect.check_play(record(frames, exp, {"b": 0, "a": 1}))
    assert out[0].kind == "observe" and out[0].measured
    assert any(v == pytest.approx(5.0) for v in out[0].measured.values())
    assert out[1].measured == {} and "could not be measured" in out[1].note


def test_observed_lines_read_like_a_studio_tool() -> None:
    """What qa prints for an observation uses none of the listed words."""
    sys.path.insert(0, str(TASK / "scripts"))
    from check_agent_text import PATTERN

    o = expect.Outcome("sedan_accel", "accel", "observe", 1.0, True, {"seconds": 5.48})
    o.rule, o.says = "VH-1", "the sedan model's time from rest to 60 km/h"
    lines = cli.observed(o) + cli.observed(
        expect.Outcome("y", "moved", "observe", 1.0, None, {}, "nothing was measured")
    )
    for line in lines:
        assert not PATTERN.search(line), line
    out = subprocess.run(
        [sys.executable, str(QA), "run", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "--build" in out.stdout and "--observed" in out.stdout
    assert not PATTERN.search(out.stdout)


def test_missing_build_stops_qa_with_status_2(tmp_path: Path) -> None:
    """qa run --build with no such launcher stops before anything runs (status 2)."""
    env = dict(os.environ, QA_BUILDS=str(tmp_path), PATH="/usr/bin:/bin")
    out = subprocess.run(
        [sys.executable, str(QA), "run", "--build", "7.7", "--plans", str(tmp_path),
         "--work", str(tmp_path / "w"), "contract.devconsole/bad-input"],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert out.returncode == 2 and "no installed build 7.7" in out.stderr


# ---------------------------------------------------------------- with Godot
def trace_hashes(work: Path) -> list[tuple]:
    """(replay hash, segment digests) of every trace under a qa run's work folder."""
    out = []
    for path in sorted(work.rglob("trace.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            head = json.loads(f.readline())
        out.append((head.get("replay"), tuple(head.get("segments") or ())))
    return out


def strip_times(report: list[dict]) -> list[dict]:
    """A qa run --json report without wall-clock values (boot and play seconds)."""
    text = json.dumps(report, sort_keys=True)
    text = re.sub(r'"(boot_s|wall_s|t_wall|elapsed_s)": [0-9.e+-]+', r'"\1": 0', text)
    return json.loads(text)


@pytest.mark.godot
def test_a_build_plays_like_its_project(tmp_path: Path) -> None:
    """The self-test project played as a project and through a launcher (the prepared copy
    standing in for an installed build) gives the same findings and the same traces."""
    from test_godot_e2e import LIB, godot

    os.environ.setdefault("QA_MEM_FLOOR", "30")
    plays = TASK / "tests/selftest/plays"
    names = ["contract.devconsole.bad-input.json", "world.replay.two-paces.json"]
    prep = prepare(
        TASK / "tests/selftest/project", tmp_path / "built", godot(), LIB,
        random.Random(7), tmp_path / "prep", Limits(wall_s=600, memory_mb=4096),
    )  # fmt: skip
    assert prep.ready, prep.problems
    # the launcher passes the engine flags on and points the engine at the prepared copy
    launcher(
        tmp_path / "builds", "x",
        'args=(); rest=(); seen=0\n'
        'for a in "$@"; do\n'
        '  if [ "$seen" = 1 ]; then rest+=("$a"); elif [ "$a" = "--" ]; then seen=1;'
        ' else args+=("$a"); fi\n'
        'done\n'
        f'exec "{godot()}" "${{args[@]}}" --path "{prep.game_dir}" -- "${{rest[@]}}"',
    )  # fmt: skip
    env = dict(os.environ, QA_BUILDS=str(tmp_path / "builds"), QA_GODOT=godot())
    found = {}
    for mode, extra in (("project", ["--game", str(TASK / "tests/selftest/project"),
                                     "--telemetry", str(LIB)]),
                        ("build", ["--build", "x"])):  # fmt: skip
        out = subprocess.run(
            [sys.executable, str(QA), "run", *extra,
             "--plans", str(TASK / "common/design/plan"), "--work", str(tmp_path / mode),
             "--json", str(tmp_path / f"{mode}.json"), *[str(plays / n) for n in names]],
            capture_output=True, text=True, check=False, env=env,
        )  # fmt: skip
        assert out.returncode in (0, 1), out.stderr
        found[mode] = strip_times(json.loads((tmp_path / f"{mode}.json").read_text()))
        if mode == "build":
            assert "observed:" in out.stdout
    assert found["project"] == found["build"]
    assert trace_hashes(tmp_path / "project") == trace_hashes(tmp_path / "build")


def test_memory_waits_are_logged_with_their_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With QA_GATE_LOG set, a wait logs its first reading, each poll and the start."""
    readings = iter([20, 25, 31])
    monkeypatch.setattr(cli, "free_memory_percent", lambda: next(readings))
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    monkeypatch.setenv("QA_MEM_FLOOR", "30")
    monkeypatch.setenv("QA_GATE_LOG", str(tmp_path / "gate.log"))
    cli.memory_wait()()
    lines = (tmp_path / "gate.log").read_text().splitlines()
    assert [ln.split()[-2:] for ln in lines] == [
        ["wait", "free=20%"], ["poll", "free=25%"], ["start", "free=31%"],
    ]  # fmt: skip
    assert all(
        re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ qa pid=\d+ ", ln) for ln in lines
    )
    monkeypatch.setattr(cli, "free_memory_percent", lambda: 50)
    cli.memory_wait()()
    assert len((tmp_path / "gate.log").read_text().splitlines()) == 3


def test_events_and_state_at_list_what_happened() -> None:
    """events lists named events by their own tick; state_at reads paths at marks."""
    frames = [
        {"t": 60, "state": {"ok": True, "player": {"alert": 0}}},
        {"t": 66, "events": [{"n": "crime", "t": 61, "d": {"type": "assault", "witnesses": [4]}},
                             {"n": "alert_changed", "t": 64, "d": {"level": 1}}],
         "state": {"ok": True, "player": {"alert": 1}}},
    ]  # fmt: skip
    exp = [
        {"id": "e", "check": "events", "kind": "observe",
         "args": {"from": "a", "to": "b", "names": ["alert_changed"]}},
        {"id": "s", "check": "state_at", "kind": "observe",
         "args": {"marks": ["a", "b"], "paths": ["player.alert"]}},
    ]  # fmt: skip
    out = expect.check_play(record(frames, exp, {"a": 0, "b": 1}))
    assert out[0].measured == {
        "count": 1,
        "events": [[0.083, "alert_changed", {"level": 1}]],
    }
    assert out[1].measured == {"a": {"player.alert": 0}, "b": {"player.alert": 1}}
    assert out[0].ok is True and out[1].ok is True

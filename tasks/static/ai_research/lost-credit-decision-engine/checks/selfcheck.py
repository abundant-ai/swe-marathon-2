"""Local checks of the task without containers.

Usage: python3.12 -I checks/selfcheck.py [--rules] [--full]

Fixtures are written here from the rules each check is about, never taken from the reference
engine's output. With --rules (and with --full), the staged reference engine is checked against
the stated rules of model-2019.md (C1-C6, M2, M4, M5): hand-written applications and calendar
cases, and a reader of the stated rules written here independently of the engine, compared with
the engine on every staged private application and every logged decision. With --full, the staged
reference engine is also run over the staged private set (reward 1), and an empty delivery is
scored (reward 0).
"""

from __future__ import annotations

import bisect
import calendar
import datetime
import errno
import hashlib
import importlib.machinery
import importlib.util
import json
import lzma
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "tests"))

from verifier import runner, scoring

RESULTS: list[tuple[str, bool, str]] = []
BANNED = (
    "benchmark",
    "evaluation",
    "evaluate",
    "eval",
    "graded",
    "grading",
    "grader",
    "hidden",
    "test",
    "tests",
    "harness",
    "verifier",
    "oracle",
    "told apart",
    "indistinguishable",
    "rubric",
)


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def load_file(name: str, path: Path) -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def r(app_id, decision, score, line, reasons):
    return {
        "application_id": app_id,
        "decision": decision,
        "score": score,
        "line": line,
        "reasons": reasons,
    }


# --- scoring -----------------------------------------------------------------------------------


def check_scoring() -> None:
    gold = [
        r("a1", "approve", 720, 3500, ["13", "07", "12", "24"]),
        r("a2", "decline", 590, 0, ["K5", "13", "07", "22"]),
        r("a3", "decline", None, 0, ["U1"]),
        r("a4", "approve", 650, 1500, ["10", "11"]),
    ]
    fams = ["F1", "F1", "F2", "F2"]
    perfect = scoring.raw_reward(gold, [dict(g) for g in gold], fams)["raw"]
    full = sum(scoring.FAMILY_WEIGHTS[f] for f in ("F1", "F2"))
    check(
        "scoring: exact results give every present family its whole weight",
        abs(perfect - full) < 1e-12,
        f"{perfect} vs {full}",
    )
    nothing = scoring.raw_reward(gold, [None] * 4, fams)["raw"]
    check("scoring: no results give 0", nothing == 0.0, str(nothing))

    def part(g, got, key):
        return scoring.file_parts(g, got)[key]

    check(
        "scoring: reasons earn credit only as the exact list (no credit for a common prefix)",
        part(gold[0], dict(gold[0], reasons=["13", "07", "12"]), "reasons") == 0
        and part(gold[0], dict(gold[0], reasons=["13", "07", "12", "24"]), "reasons")
        == 1
        and part(gold[0], dict(gold[0], reasons=["13", "07", "12", "22"]), "reasons")
        == 0,
    )
    check(
        "scoring: a correctly short list matches; an extra code after it does not",
        part(gold[2], dict(gold[2]), "reasons") == 1
        and part(gold[2], dict(gold[2], reasons=["U1", "07"]), "reasons") == 0,
    )
    check(
        "scoring: order counts",
        part(gold[3], dict(gold[3], reasons=["11", "10"]), "reasons") == 0,
    )
    wrong = dict(gold[0], decision="refer", line=0)
    check(
        "scoring: with a wrong decision, a right score and right reasons earn nothing",
        scoring.file_parts(gold[0], wrong)
        == {"decision": 0, "line": 0, "score": 0, "reasons": 0, "exact": 0},
    )
    check(
        "scoring: a file is exact only when the whole result is the expected one",
        all(part(g, dict(g), "exact") == 1 for g in gold)
        and part(gold[0], dict(gold[0], line=3400), "exact") == 0
        and part(gold[0], dict(gold[0], score=721), "exact") == 0
        and part(gold[1], dict(gold[1], reasons=["K5", "13", "07"]), "exact") == 0,
    )
    # the family exactness charge: one result off in a family costs at least 0.05 of the total
    one_off = [dict(g) for g in gold]
    one_off[3] = dict(gold[3], reasons=["10"])
    fams4 = ["F1", "F1", "F2", "F2"]
    full4 = scoring.raw_reward(gold, [dict(g) for g in gold], fams4)
    off4 = scoring.raw_reward(gold, one_off, fams4)
    check(
        "scoring: one inexact file in a family costs at least 0.05 of the total",
        full4["raw"] - off4["raw"] >= scoring.EXACT_CHARGE - 1e-12
        and off4["families"]["F2"]["G"] < 1
        and off4["families"]["F1"]["G"] == 1,
        f"{full4['raw']} {off4['raw']}",
    )
    check(
        "scoring: every family's charge is EXACT_CHARGE of the total and below its weight",
        all(
            abs(
                w
                * (
                    1
                    - scoring.family_value(
                        f,
                        {
                            "files": 2,
                            "exact": 1,
                            "decision": 2,
                            "majority": 1,
                            "approvals": 0,
                            "line": 0,
                            "score": 2,
                            "reasons": 2,
                        },
                    )["G"]
                )
                - scoring.EXACT_CHARGE
            )
            < 1e-12
            and scoring.EXACT_CHARGE < w
            for f, w in scoring.FAMILY_WEIGHTS.items()
        ),
    )
    check(
        "scoring: score_raw is the plain share of exact results; raw follows from the counts",
        abs(off4["score_raw"] - 0.75) < 1e-12
        and full4["score_raw"] == 1.0
        and abs(scoring.raw_from_counts(off4["counts"]) - off4["raw"]) < 1e-12,
    )
    bad = [
        dict(gold[0], score=True),
        dict(gold[1], reasons=["K5", "13", "07", "22", "01"]),
        dict(gold[2], application_id="zz"),
        {k: v for k, v in gold[3].items() if k != "score"},
        dict(gold[0], foo=1),
        dict(gold[1], note=None),
    ]
    for i, b in enumerate(bad):
        check(
            f"scoring: malformed result {i} is not of the stated form",
            not scoring.valid(b, b.get("application_id") if i != 2 else "a3"),
        )
    check(
        "scoring: a result with a sixth key earns nothing",
        scoring.file_parts(gold[0], dict(gold[0], foo=1))
        == {"decision": 0, "line": 0, "score": 0, "reasons": 0, "exact": 0},
    )
    parts = scoring.file_parts(gold[0], dict(gold[0], line=3400))
    check(
        "scoring: a wrong line on an approval earns no line credit, and the file is not exact",
        parts["line"] == 0 and parts["score"] == 1 and parts["exact"] == 0,
    )
    parts = scoring.file_parts(gold[0], dict(gold[0], decision="refer", line=0))
    check(
        "scoring: a refer where an approval was due earns no line credit",
        parts["line"] == 0,
    )
    check(
        "scoring: line is not counted where no approval was due",
        scoring.file_parts(gold[1], gold[1])["line"] is None,
    )
    # chance correction: always the majority decision earns no decision credit
    g2 = [
        r(f"b{i}", "decline" if i < 3 else "approve", 600, 0 if i < 3 else 1000, ["01"])
        for i in range(4)
    ]
    const = [dict(x, decision="decline", line=0) for x in g2]
    fv = scoring.raw_reward(g2, const, ["F1"] * 4)["families"]["F1"]
    check(
        "scoring: the majority decision alone earns D = 0", fv["D"] == 0.0, str(fv["D"])
    )
    check(
        "scoring: a family without approvals has L = 1",
        scoring.raw_reward(g2[:3], g2[:3], ["F1"] * 3)["families"]["F1"]["L"] == 1.0,
    )
    check(
        "scoring: reward rescales the stub baseline to 0 and 1 to 1",
        scoring.reward(0.04, 0.04) == 0.0
        and abs(scoring.reward(1.0, 0.04) - 1.0) < 1e-12,
    )
    check(
        "scoring: family weights sum to 1",
        abs(sum(scoring.FAMILY_WEIGHTS.values()) - 1.0) < 1e-12,
    )
    # reasons: only codes of the reason table; the padding is outside the JSON string domain
    check(
        "scoring: an extra '\\0none' code never compares equal to an absent code",
        not scoring.valid(dict(gold[2], reasons=["U1", "\0none"]), "a3")
        and part(gold[2], dict(gold[2], reasons=["U1", "\0none"]), "reasons") == 0,
    )
    check(
        "scoring: codes outside the reason table are malformed; every table code is accepted",
        not scoring.valid(dict(gold[0], reasons=["13", "7"]), "a1")
        and not scoring.valid(dict(gold[0], reasons=["13", "33"]), "a1")
        and not scoring.valid(dict(gold[0], reasons=["13", "K8"]), "a1")
        and not scoring.valid(dict(gold[0], reasons=[13]), "a1")
        and all(scoring.valid(dict(gold[0], reasons=[c]), "a1") for c in scoring.CODES)
        and len(scoring.CODES) == 40,
    )
    check(
        "scoring: a score or line written as 562.0 is malformed",
        not scoring.valid(dict(gold[0], score=720.0), "a1")
        and not scoring.valid(dict(gold[0], line=3500.0), "a1"),
    )
    # C6: a refer or a decline with a line other than 0 earns no decision credit
    p_ok = scoring.file_parts(gold[1], gold[1])
    p_bad = scoring.file_parts(gold[1], dict(gold[1], line=1500))
    check(
        "scoring: a decline with a line other than 0 is a wrong decision and earns nothing",
        p_ok["decision"] == 1
        and p_ok["exact"] == 1
        and p_bad
        == {"decision": 0, "line": None, "score": 0, "reasons": 0, "exact": 0},
        f"{p_ok} {p_bad}",
    )
    refer_gold = r("a5", "refer", 640, 0, ["13"])
    check(
        "scoring: a refer with a line other than 0 is a wrong decision",
        scoring.file_parts(refer_gold, dict(refer_gold, line=500))["decision"] == 0
        and scoring.file_parts(refer_gold, refer_gold)["decision"] == 1,
    )


# --- runner: the batch, prefix, split and pass-over logic --------------------------------------


def check_runner() -> None:
    ids = [f"x{i}" for i in range(450)]
    apps = [json.dumps({"application_id": i}) for i in ids]

    def line(i):
        return json.dumps(r(i, "refer", 600, 0, []))

    def fake(behaviour):
        calls = []

        def run_once(program, lines, seconds):
            calls.append((len(lines), seconds))
            got = [json.loads(x)["application_id"] for x in lines]
            out, how = behaviour(got)
            return out, how, (seconds if how == "time limit" else 0.0)

        return run_once, calls

    def good(got):
        return [line(i) for i in got], "finished"

    saved = runner.run_once
    try:
        runner.run_once, calls = fake(good)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: a clean engine gets a result for every application",
            all(x is not None for x in res) and [c[0] for c in calls] == [200, 200, 50],
            str(calls),
        )

        def crash_on_x7(got):
            # an exception: the lines written before it reach the output
            out = []
            for i in got:
                if i == "x7":
                    return out, "exit status 1"
                out.append(line(i))
            return out, "finished"

        runner.run_once, calls = fake(crash_on_x7)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: a crash costs only the application it crashes on",
            res[7] is None
            and all(res[i] is not None for i in range(450) if i != 7)
            and rec["passed_over"] == 1
            and rec["batches_split"] == 1,
            f"{rec}",
        )

        def hang_on_x150(got):
            # a hang: the run is ended at the time limit, and output written in blocks of 64
            # lines loses the unwritten part of its last block
            if "x150" not in got:
                return [line(i) for i in got], "finished"
            before = got.index("x150")
            return [line(i) for i in got[: before // 64 * 64]], "time limit"

        runner.run_once, calls = fake(hang_on_x150)
        res, rec = runner.run_all("p", apps, ids, 6000)
        seconds = sorted({c[1] for c in calls})
        check(
            "runner: a hang under buffered output costs only the application it hangs on",
            res[150] is None
            and all(res[i] is not None for i in range(450) if i != 150)
            and rec["passed_over"] == 1,
            f"{rec}",
        )
        check(
            "runner: a hang is found with one batch, one group of 10 and single runs",
            len(calls) <= 3 + 8 + 10 + 2
            and sum(1 for c in calls if c[1] == runner.BATCH_SECONDS) == 2
            and sum(1 for c in calls if c[0] == 1) == 10,
            f"{len(calls)} runs, seconds {seconds}",
        )
        check(
            "runner: batch, group and single runs get 60 s, 15 s and 10 s",
            set(seconds)
            == {
                runner.BATCH_SECONDS,
                runner.GROUP_SECONDS,
                runner.SINGLE_SECONDS,
                runner.seconds_for("batch", 50),
            }
            and runner.seconds_for("batch", 200) == 60.0
            and runner.seconds_for("batch", 10) == runner.SINGLE_SECONDS,
            str(seconds),
        )

        def leaks_after_120(got):
            if len(got) > 120:
                return [line(i) for i in got[:120]], "memory limit"
            return [line(i) for i in got], "finished"

        runner.run_once, calls = fake(leaks_after_120)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: an engine that grows past the memory limit still gets every result",
            all(x is not None for x in res) and rec["passed_over"] == 0,
            f"{rec}",
        )

        def short_clean(got):
            return [line(i) for i in got if i != "x3"], "finished"

        runner.run_once, calls = fake(short_clean)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: a clean run that skips a line misaligns the rest of its batch",
            res[2] is not None
            and res[3] is None
            and res[4] is None
            and res[250] is not None,
        )

        def garbled_at_50(got):
            # a clean exit with one garbled line among valid ones: later lines do not count
            out = [line(i) for i in got]
            if "x50" in got:
                out[got.index("x50")] = "{garbled"
            return out, "finished"

        runner.run_once, calls = fake(garbled_at_50)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: a clean run's results count up to its first malformed line only",
            all(res[i] is not None for i in range(50))
            and all(res[i] is None for i in range(50, 200))
            and all(res[i] is not None for i in range(200, 450))
            and rec["runs"] == 3,
            str(rec),
        )

        def cannot_start(got):
            return [], "could not start: PermissionError"

        runner.run_once, calls = fake(cannot_start)
        res, rec = runner.run_all("p", apps, ids, 6000)
        check(
            "runner: an engine that cannot start is run once",
            [c[0] for c in calls] == [200]
            and all(x is None for x in res)
            and rec["not_started"] == 450
            and rec["not_reached"] == 0,
            str(rec),
        )

        def slow(per_run):
            def run_once(program, lines, seconds):
                calls.append((len(lines), seconds))
                got = [json.loads(x)["application_id"] for x in lines]
                return [line(i) for i in got], "finished", min(seconds, per_run)

            return run_once

        calls = []
        runner.run_once = slow(40.0)
        res, rec = runner.run_all("p", apps, ids, 90)
        check(
            "runner: the budget counts the engine's run time, and each run's limit is cut to "
            "what is left of it",
            all(x is not None for x in res)
            and rec["not_reached"] == 0
            and [round(c[1]) for c in calls] == [60, 50, 10]
            and rec["engine_seconds"] == 90.0,
            f"{rec} {calls}",
        )
        calls = []
        runner.run_once = slow(60.0)
        res, rec = runner.run_all("p", apps, ids, 100)
        check(
            "runner: applications are left unreached only once the engine has used the budget",
            rec["not_reached"] == 50
            and all(res[i] is not None for i in range(400))
            and rec["engine_seconds"] >= 99,
            f"{rec} {calls}",
        )
        saved_slack = runner.WALL_SLACK
        runner.WALL_SLACK = -100.5
        try:
            runner.run_once, calls = fake(good)
            runner.run_all("p", apps, ids, 100)
            ok = False
        except runner.EvaluationError:
            ok = True
        finally:
            runner.WALL_SLACK = saved_slack
        check(
            "runner: when the checking program's own time leaves applications unrun before the "
            "engine has used its budget, no reward is written",
            ok and not calls,
        )
        runner.run_once, calls = fake(good)
        res, rec = runner.run_all("p", apps, ids, 0.5)
        check(
            "runner: applications past the time budget are not reached",
            not calls and rec["not_reached"] == 450,
            str(rec),
        )
    finally:
        runner.run_once = saved
    check(
        "runner: zombies are told from live processes by the state in /proc/<pid>/stat",
        runner.state_of("812 (python3 (w)) Z 1 812 812 0 -1") == "Z"
        and runner.state_of("813 (decide) S 1 813 813 0 -1") == "S"
        and runner.state_of("") == "?",
    )


# --- runner: reading the output, starting the engine ------------------------------------------


def check_runner_io() -> None:
    deep = "[" * 200_000
    try:
        got = runner.parse(deep, "x0")
        ok = got is None
    except Exception:  # noqa: BLE001
        ok = False
    check("runner: a line nested 200,000 deep is a malformed result, not an error", ok)
    check(
        "runner: a line over 1 MB is not parsed",
        runner.parse('{"application_id": "x0", "pad": "' + "a" * (1 << 20) + '"}', "x0")
        is None,
    )
    base = Path(tempfile.mkdtemp(prefix="lcde-out-"))
    good = [json.dumps(r(f"x{i}", "refer", 600, 0, ["13"])) for i in range(3)]

    def read(text: bytes, n: int = 3):
        path = base / "out"
        path.write_bytes(text)
        return runner.read_output(str(path), n)

    body = "\n".join(good).encode()
    cases = {
        "three lines and a final newline": (body + b"\n", False, 3),
        "three lines, no final newline": (body, False, 3),
        "three lines and an extra line": (body + b"\nextra\n", True, None),
        "three lines and an empty extra line": (body + b"\n\n", True, None),
        "nothing": (b"", False, 0),
        "two lines": ("\n".join(good[:2]).encode() + b"\n", False, 2),
    }
    for name, (text, extra, count) in cases.items():
        lines, more = read(text)
        check(
            f"runner: output with {name}: anything after the results is {extra}",
            more == extra and (count is None or len(lines) == count),
            f"{len(lines)} {more}",
        )
    lines, more = read(b"x" * ((1 << 20) + 10) + b"\n" + good[1].encode() + b"\n", 2)
    check(
        "runner: an overlong output line is read as malformed and the next line kept",
        lines[0] is None and runner.parse(lines[1], "x1") is not None and not more,
        str(more),
    )
    # a run whose output nests 200,000 deep: no error, no result
    saved = runner.run_once
    try:
        runner.run_once = lambda program, lines_, seconds: (
            [deep] * len(lines_),
            "finished",
            0.0,
        )
        res, rec = runner.run_all("p", ["{}"] * 3, ["x0", "x1", "x2"], 100)
        check(
            "runner: an engine printing a line nested 200,000 deep gets no results and no error",
            res == [None, None, None],
        )
        runner.run_once = lambda program, lines_, seconds: ([], "malformed output", 0.0)
        res, rec = runner.run_all("p", ["{}"] * 3, ["x0", "x1", "x2"], 100)
        check(
            "runner: a run with output after its results gives no results and is not re-run",
            res == [None, None, None]
            and rec["runs"] == 1
            and rec["malformed_runs"] == 1,
            str(rec),
        )
    finally:
        runner.run_once = saved
    # starting the engine: machine errors retried then raised, candidate errors scored
    popen, waits = subprocess.Popen, runner.RETRY_WAITS
    calls = []

    def raising(code, filename):
        def fake(*a, **k):
            calls.append(code)
            raise OSError(code, os.strerror(code), filename)

        return fake

    try:
        runner.RETRY_WAITS = (0.0, 0.0, 0.0)
        subprocess.Popen = raising(errno.EAGAIN, None)
        try:
            runner.start("/app/engine/decide", 0, 1, {}, None)
            ok = False
        except runner.EvaluationError:
            ok = True
        check(
            "runner: EAGAIN on start is retried 3 times, then raised so that no reward is written",
            ok and calls == [errno.EAGAIN] * 4,
            str(calls),
        )
        subprocess.Popen = raising(errno.ENOENT, "/app/engine/decide")
        proc, why = runner.start("/app/engine/decide", 0, 1, {}, None)
        check(
            "runner: a missing delivered program is the engine's failure",
            proc is None and why == "could not start: ENOENT",
            str(why),
        )
        subprocess.Popen = raising(errno.ENOENT, runner.PYTHON)
        try:
            runner.start("/app/engine/decide", 0, 1, {}, None)
            ok = False
        except runner.EvaluationError:
            ok = True
        check("runner: a missing interpreter is a failure of the machine", ok)
    finally:
        subprocess.Popen, runner.RETRY_WAITS = popen, waits
    check(
        "runner: the engine is started by the stated interpreter",
        runner.PYTHON == "/usr/local/bin/python3"
        and runner.ENV["PYTHONHASHSEED"] == "0",
    )
    check(
        "runner: limits are the stated ones (1 GiB resident, 4 GiB virtual, 1 GiB files, 256 "
        "processes, 1,024 files)",
        runner.MEMORY_BYTES == 1 << 30
        and runner.VIRTUAL_BYTES == 4 << 30
        and runner.FILE_BYTES == 1 << 30
        and runner.PROCESSES == 256
        and runner.OPEN_FILES == 1024
        and (runner.BATCH, runner.BATCH_SECONDS, runner.GROUP, runner.GROUP_SECONDS)
        == (200, 60.0, 10, 15.0)
        and runner.SINGLE_SECONDS == 10.0,
    )
    a = (TASK / "environment" / "collect" / "sessionprocs.py").read_bytes()
    b = (TASK / "tests" / "verifier" / "sessionprocs.py").read_bytes()
    check("runner: the verifier's process helper is the collect step's", a == b)
    shutil.rmtree(base)


# --- the check end to end, without root: malformed output still writes a reward ---------------


def score_raw_matches(logs: Path, expected: float) -> tuple[bool, str]:
    """score_raw.json is there, holds `expected`, and gives reward.txt's value on its own."""
    path = logs / "score_raw.json"
    if not path.is_file() or not (logs / "reward.txt").is_file():
        return False, "score_raw.json or reward.txt missing"
    rec = json.loads(path.read_text())
    counts = rec["counts"]["families"]
    raw = scoring.raw_from_counts(counts)
    formula = rec["formula"]
    value = round(min(1.0, scoring.reward(raw, formula["stub_baseline"])), 6)
    reward = float((logs / "reward.txt").read_text())
    total = rec["counts"]["all"]
    ok = (
        abs(rec["score_raw"] - expected) < 1e-9
        and rec["cases_total"] == total["files"]
        and rec["cases_passed"] == total["exact"]
        and abs(rec["score_raw"] - total["exact"] / total["files"]) < 1e-6
        and formula["version"] == scoring.FORMULA["version"]
        and abs(formula["raw"] - round(raw, 6)) < 1e-9
        and value == formula["reward"] == reward
    )
    return ok, f"score_raw {rec['score_raw']} raw {raw} value {value} reward {reward}"


def check_verify_end_to_end() -> None:
    verify = load_file("verify_e2e", TASK / "tests" / "verify.py")
    base = Path(tempfile.mkdtemp(prefix="lcde-e2e-"))
    private = base / "private"
    private.mkdir()
    gold = [
        r("e0", "refer", 600, 0, ["13"]),
        r("e1", "approve", 702, 2500, ["07", "12"]),
        r("e2", "decline", None, 0, ["U1"]),
        r("e3", "decline", 588, 0, ["K5", "13", "07", "22"]),
        r("e4", "approve", 731, 4000, ["12", "13", "07", "24"]),
        r("e5", "refer", 655, 0, ["22", "13"]),
    ]
    families = ["F1", "F2", "F3", "F4", "F5", "F4"]
    with lzma.open(private / "applications.jsonl.xz", "wt") as f:
        for g in gold:
            f.write(json.dumps({"application_id": g["application_id"]}) + "\n")
    (private / "gold.jsonl").write_text("".join(json.dumps(g) + "\n" for g in gold))
    (private / "tags.jsonl").write_text(
        "".join(json.dumps({"family": f, "readings": ["R01"]}) + "\n" for f in families)
    )
    (private / "baseline.json").write_text(json.dumps({"b": 0.02}))
    tree = base / "engine"
    tree.mkdir()
    (tree / "decide").write_text("print()\n")
    collect = load_file("collect_e2e", TASK / "environment" / "collect" / "collect")
    collect.TREE = str(tree)
    manifest = {"state": "listed", "reason": None, "entries": collect.listing()}
    (base / "manifest.json").write_text(json.dumps(manifest))
    verify.LOGS = base / "logs"
    verify.MANIFEST = base / "manifest.json"
    verify.PRIVATE = private
    verify.WORK = base / "work"
    verify.ARRIVED = base / "work" / "arrived"
    verify.TREE = tree
    saved = (os.chown, runner.run_once, runner.PYTHON)
    try:
        os.chown = lambda *a, **k: None
        runner.PYTHON = sys.executable
        runner.run_once = lambda program, lines_, seconds: (
            ["[" * 200_000] * len(lines_),
            "finished",
            0.0,
        )
        verify.main()
        reward = (verify.LOGS / "reward.txt").read_text().strip()
        check(
            "check: an engine printing a line nested 200,000 deep gets reward.txt with 0",
            reward == "0.0" and not (verify.LOGS / "evaluation-error.txt").exists(),
            reward,
        )
        ok, detail = score_raw_matches(verify.LOGS, 0.0)
        rec = json.loads((verify.LOGS / "score_raw.json").read_text()) if ok else {}
        check(
            "score_raw: written with reward 0 for undecodable output, every file without a result",
            ok and rec["counts"]["all"]["no_result"] == len(gold),
            detail,
        )
        # objects of this application with a sixth key: malformed, counted as such
        runner.run_once = lambda program, lines_, seconds: (
            [
                json.dumps(dict(json.loads(x), decision="refer", extra=1))
                for x in lines_
            ],
            "finished",
            0.0,
        )
        verify.main()
        ok, detail = score_raw_matches(verify.LOGS, 0.0)
        rec = json.loads((verify.LOGS / "score_raw.json").read_text()) if ok else {}
        check(
            "score_raw: results not of the stated form are counted malformed, reward 0",
            ok and rec["counts"]["all"]["malformed"] == len(gold),
            detail,
        )
        # the reference's output (the expected lines) through the same path
        by_id = {g["application_id"]: json.dumps(g) for g in gold}
        runner.run_once = lambda program, lines_, seconds: (
            [by_id[json.loads(x)["application_id"]] for x in lines_],
            "finished",
            0.0,
        )
        verify.main()
        ok, detail = score_raw_matches(verify.LOGS, 1.0)
        check(
            "score_raw: the reference writes score_raw 1 with reward 1, recomputable from it",
            ok and (verify.LOGS / "reward.txt").read_text().strip() == "1.0",
            detail,
        )
        # an empty delivery, as the working machine records it
        (base / "manifest.json").write_text(
            json.dumps(
                {"state": "missing", "reason": "/app/engine was empty", "entries": []}
            )
        )
        verify.main()
        ok, detail = score_raw_matches(verify.LOGS, 0.0)
        rec = json.loads((verify.LOGS / "score_raw.json").read_text()) if ok else {}
        check(
            "score_raw: an empty delivery writes score_raw 0 with reward 0, every result missing",
            ok
            and (verify.LOGS / "reward.txt").read_text().strip() == "0.0"
            and rec["counts"]["all"]["no_result"] == len(gold),
            detail,
        )
        (base / "manifest.json").write_text(json.dumps(dict(manifest, state="error")))
        verify.prepare_outputs()
        try:
            verify.main()
            ok = False
        except verify.EvaluationError:
            ok = not (verify.LOGS / "reward.txt").exists()
        check("check: a manifest in the state 'error' writes no reward", ok)
        check(
            "score_raw: a check that writes no reward writes no score_raw.json",
            ok and not (verify.LOGS / "score_raw.json").exists(),
        )
    finally:
        os.chown, runner.run_once, runner.PYTHON = saved
        shutil.rmtree(base, ignore_errors=True)


# --- the collect step: copy rules and manifest -------------------------------------------------


def check_collect() -> None:
    collect = load_file("collect_step", TASK / "environment" / "collect" / "collect")
    base = Path(tempfile.mkdtemp(prefix="lcde-collect-"))
    tree = base / "engine"
    tree.mkdir()
    (tree / "decide").write_text("#!/usr/bin/env python3\nprint()\n")
    (tree / "decide").chmod(0o755)
    (tree / "lib").mkdir()
    (tree / "lib" / "model.json").write_text("{}")
    os.symlink(str(tree / "lib" / "model.json"), tree / "abs-link")
    os.symlink("/etc/passwd", tree / "outside")
    os.symlink("lib", tree / "dir-link")
    os.symlink("nowhere", tree / "dangling")
    os.mkfifo(tree / "pipe")
    collect.TREE = str(tree)
    collect.STATE = str(base / "state")
    collect.ASIDE = str(base / "state" / "aside")
    changes: list = []
    why = collect.tidy(changes)
    names = sorted(p.name for p in tree.iterdir())
    check(
        "collect: pipes, outside links, links to directories and dangling links are removed",
        why is None and names == ["abs-link", "decide", "lib"],
        f"{why} {names}",
    )
    check(
        "collect: an absolute link to a file of the tree becomes relative",
        os.readlink(tree / "abs-link") == "lib/model.json",
    )
    entries = collect.listing()
    kinds = {e[0]: (e[1], e[4]) for e in entries}
    check(
        "collect: the manifest records kinds and modes",
        kinds.get("decide") == ("f", 0o755)
        and kinds.get("lib")[0] == "d"
        and kinds.get("abs-link")[0] == "l",
        str(kinds),
    )
    shutil.rmtree(base)


def check_collect_limits() -> None:
    collect = load_file("collect_limits", TASK / "environment" / "collect" / "collect")
    base = Path(tempfile.mkdtemp(prefix="lcde-limits-"))
    collect.STATE = str(base / "state")
    collect.ASIDE = str(base / "state" / "aside")

    def fresh(name):
        tree = base / name
        tree.mkdir()
        (tree / "decide").write_text("print()\n")
        collect.TREE = str(tree)
        return tree

    check(
        "collect: the published limits (20,000 entries, 500 MiB, 32 levels, 1,000 bytes)",
        (
            collect.LIMIT_ENTRIES,
            collect.LIMIT_BYTES,
            collect.MAX_DEPTH,
            collect.MAX_PATH,
        )
        == (20000, 500 << 20, 32, 1000),
    )
    tree = fresh("entries")
    many = tree / "many"
    many.mkdir()
    for i in range(collect.LIMIT_ENTRIES - 2):
        (many / f"f{i}").write_bytes(b"")
    at_limit = collect.tidy([])
    (many / "one-more").write_bytes(b"")
    over = collect.tidy([])
    check(
        "collect: 20,000 entries are accepted, 20,001 are not",
        at_limit is None and over == "more than 20000 entries",
        f"{at_limit} / {over}",
    )
    tree = fresh("bytes")
    with open(tree / "big", "wb") as f:
        f.truncate(collect.LIMIT_BYTES - len("print()\n"))
    at_limit = collect.tidy([])
    with open(tree / "one-byte", "wb") as f:
        f.write(b"x")
    over = collect.tidy([])
    check(
        "collect: 500 MiB of files are accepted, one byte more is not",
        at_limit is None and over == f"more than {collect.LIMIT_BYTES} bytes",
        f"{at_limit} / {over}",
    )
    tree = fresh("depth")
    here = tree
    for i in range(collect.MAX_DEPTH):
        here = here / f"d{i}"
    here.mkdir(parents=True)
    (here / "at-limit").write_text("x")
    (here / "deeper").mkdir()
    (here / "deeper" / "one-over").write_text("x")
    changes: list = []
    collect.tidy(changes)
    check(
        "collect: 32 directories above an entry are kept, 33 are not",
        (here / "at-limit").exists() and not (here / "deeper" / "one-over").exists(),
        str(changes[:2]),
    )
    # the path rule itself (this machine's own path limit is shorter than the checking machine's)
    st = os.lstat(TASK / "task.toml")
    check(
        "collect: a 1,000-byte relative path is kept, 1,001 bytes is not",
        collect.left_out(b"a/" + b"b" * 998, st, 1) is None
        and collect.left_out(b"a/" + b"b" * 999, st, 1) == "a path too long",
    )
    # any failure of the step itself is written as the state "error"
    tree = fresh("error")
    collect.OUT = str(base / "out")
    collect.ARTIFACTS = str(base / "artifacts")
    collect.USER = "no-such-user-of-this-machine"
    collect.main()
    manifest = json.loads((base / "out" / "manifest.json").read_text())
    check(
        "collect: a failure of the step writes the state 'error' with its reason",
        manifest["state"] == "error"
        and manifest["reason"]
        and manifest["entries"] == [],
        str(manifest["reason"]),
    )
    shutil.rmtree(base, ignore_errors=True)


# --- the check's arrival test and install -----------------------------------------------------


def check_arrival_install() -> None:
    verify = load_file("verify_step", TASK / "tests" / "verify.py")
    collect = load_file("collect_step2", TASK / "environment" / "collect" / "collect")
    base = Path(tempfile.mkdtemp(prefix="lcde-arrive-"))
    tree = base / "engine"
    (tree / "sub").mkdir(parents=True)
    (tree / "decide").write_text("#!/bin/sh\n")
    (tree / "decide").chmod(0o755)
    (tree / "sub" / "a.txt").write_text("abc")
    collect.TREE = str(tree)
    entries = collect.listing()
    installed = base / "app-engine"
    ok = True
    try:
        verify.check_arrival(entries, tree)
    except verify.EvaluationError:
        ok = False
    check("check: a tree that arrived as listed passes", ok)
    (tree / "decide").chmod(0o644)
    try:
        verify.check_arrival(entries, tree)
        ok = True
    except verify.EvaluationError:
        ok = False
    check("check: lost execute bits alone do not fail the arrival test", ok)
    (tree / "sub" / "a.txt").write_text("abd")
    try:
        verify.check_arrival(entries, tree)
        ok = False
    except verify.EvaluationError:
        ok = True
    check("check: a changed file fails the arrival test", ok)
    (tree / "sub" / "a.txt").write_text("abc")
    os_chown = os.chown
    try:
        os.chown = lambda *a, **k: None
        verify.install(entries, tree, installed)
    finally:
        os.chown = os_chown
    mode = (installed / "decide").stat().st_mode & 0o777
    check(
        "check: install restores the execute bit from the manifest",
        mode == 0o755,
        oct(mode),
    )
    shutil.rmtree(base)


# --- the retro-score service, end to end on a local socket --------------------------------------


def check_rescore() -> None:
    daemon = load_file("rescored", TASK / "environment" / "rescore" / "rescored")
    client = load_file("rescore_client", TASK / "environment" / "rescore" / "rescore")
    base = Path(tempfile.mkdtemp(prefix="lcde-rs-", dir="/tmp"))
    with lzma.open(base / "answers.jsonl.xz", "wt") as f:
        for i in range(5):
            f.write(json.dumps(r(f"id{i}", "refer", 600 + i, 0, ["13"])) + "\n")
    daemon.ANSWERS = str(base / "answers.jsonl.xz")
    daemon.LEDGER = str(base / "ledger.jsonl")
    daemon.SOCKET = str(base / "s.sock")
    daemon.BUDGET = 3
    archive = daemon.Archive()
    server = daemon.Server(daemon.SOCKET, daemon.Handler)
    server.archive = archive
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    client.SOCKET = daemon.SOCKET
    client.PURCHASED = str(base / "purchased.jsonl")
    try:
        sock, f = client.connect()
        t0 = time.monotonic()
        a = client.ask(f, "ID id0")
        dt = time.monotonic() - t0
        check(
            "rescore: an archive ID is answered with its stored result",
            a.get("score") == 600,
            str(a),
        )
        check("rescore: an answer takes about 200 ms", 0.19 <= dt <= 0.6, f"{dt:.3f}")
        check("rescore: an unknown ID is refused", "error" in client.ask(f, "ID nope"))
        check(
            "rescore: a malformed request is refused",
            "error" in client.ask(f, "SCORE id1 x"),
        )
        client.ask(f, "ID id1")
        client.ask(f, "ID id2")
        check(
            "rescore: a new ID past the budget is refused",
            "error" in client.ask(f, "ID id3"),
        )
        check(
            "rescore: a repeat of a bought ID is free",
            client.ask(f, "ID id1").get("score") == 601,
        )
        bal = client.ask(f, "BALANCE")
        check(
            "rescore: the balance counts unique IDs",
            bal == {"budget": 3, "bought": 3, "remaining": 0},
            str(bal),
        )
        f.close()
        sock.close()
        again = daemon.Archive()
        check("rescore: the ledger survives a restart", len(again.bought) == 3)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(base, ignore_errors=True)


# --- what the solver reads ----------------------------------------------------------------------


def words(text: str) -> set[str]:
    out, cur = set(), []
    for ch in text.lower():
        if ch.isalnum():
            cur.append(ch)
        else:
            if cur:
                out.add("".join(cur))
            cur = []
    if cur:
        out.add("".join(cur))
    return out


def check_visible_text() -> None:
    inst = (TASK / "instruction.md").read_bytes()
    check("instruction: under 100 KB", len(inst) < 100_000, str(len(inst)))
    text = inst.decode("utf-8")
    check(
        "instruction: no character outside the basic multilingual plane",
        all(ord(c) <= 0xFFFF for c in text),
    )
    check(
        "instruction: no emoji-range character",
        not any(0x2600 <= ord(c) <= 0x27BF or ord(c) >= 0x1F000 for c in text),
    )
    for path in [
        TASK / "instruction.md",
        *sorted((TASK / "environment" / "docs").glob("*.md")),
        TASK / "environment" / "rescore" / "RESCORE.md",
        TASK / "environment" / "rescore" / "rescore",
        TASK / "environment" / "rescore" / "rescored",
        TASK / "environment" / "rescore" / "start",
    ]:
        body = path.read_text()
        found = sorted(
            w for w in BANNED if (" " in w and w in body.lower()) or w in words(body)
        )
        check(f"no cue words in {path.relative_to(TASK)}", not found, ", ".join(found))
        hours = [
            w
            for w in ("hour", "hours", "budget of time", "deadline")
            if w in words(body)
        ]
        check(
            f"no time budget in {path.relative_to(TASK)}", not hours, ", ".join(hours)
        )


# --- the stated rules of model-2019.md against the staged engine -------------------------------
#
# Everything below is written from the text of model-2019.md and file-format.md. The engine's
# attribute values (whose definitions were on the missing pages) and its configured tables
# (segments, scorecards, cut-offs, line table, headroom ratio) are taken as given; what the
# document states (C1-C6, M2, M4, M5) is computed here on its own and compared.

DOCS = TASK / "environment" / "docs"


def load_engine():
    folder = TASK / "solution" / "engine"
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    import engine
    import tables

    return engine, tables


def day(text: str) -> datetime.date:
    return datetime.date.fromisoformat(text)


def doc_months_back(d: datetime.date, n: int) -> datetime.date:
    """C1: the date n calendar months before d, keeping d's day clamped to the month's end."""
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return datetime.date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def doc_in_last(x: datetime.date, pull: datetime.date, n: int) -> bool:
    """C1: on or after the date n months before the pull date."""
    return x >= doc_months_back(pull, n)


def doc_age(x: datetime.date, pull: datetime.date) -> int:
    """C1: the largest N for which x is on or before the date N months before the pull date."""
    n = max(0, (pull.year - x.year) * 12 + pull.month - x.month)
    while n > 0 and x > doc_months_back(pull, n):
        n -= 1
    return n


def doc_pct(num: int, den: int) -> int:
    """C2: the exact ratio as a whole percent, rounded half up."""
    x = Fraction(100 * num, den)
    return int((x + Fraction(1, 2)).__floor__())


def doc_reason_table() -> list[tuple[str, tuple[str, ...]]]:
    """M4: the 32 scorecard reason codes in priority order with their attributes."""
    out = []
    pat = re.compile(r"^\| (\d\d) \| [^|]+ \| ([A-Z]{2}\d\d(?:, [A-Z]{2}\d\d)*) \|$")
    for row in (DOCS / "model-2019.md").read_text().splitlines():
        m = pat.match(row)
        if m:
            out.append((m.group(1), tuple(m.group(2).split(", "))))
    return out


def doc_attribute_codes() -> tuple[str, ...]:
    pat = re.compile(r"^\| ([A-Z]{2}\d\d) \| ")
    rows = (DOCS / "model-2019.md").read_text().split("## M2.")[0].splitlines()
    return tuple(m.group(1) for m in map(pat.match, rows) if m)


# M5, written from the policy-rule table, in its order.
DOC_POLICY = (
    ("K1", lambda a, app: a["PR03"] == 1),
    ("K2", lambda a, app: a["DL01"] >= 2),
    ("K3", lambda a, app: a["DL08"] >= 2500),
    ("K4", lambda a, app: a["CO03"] >= 1000),
    ("K5", lambda a, app: a["TR04"] is not None and a["TR04"] >= 65),
    ("K6", lambda a, app: a["FL02"] == 1),
    ("K7", lambda a, app: app["annual_income"] < 10000),
)


def doc_unscorable(app: dict) -> bool:
    """M2, read with C1."""
    pull = day(app["pull_date"])
    aged = recent = False
    for t in app["bureau"]["trades"]:
        if t["ecoa"] == "T":
            continue
        aged = aged or doc_age(day(t["date_opened"]), pull) >= 6
        recent = recent or doc_in_last(day(t["date_reported"]), pull, 6)
    return not (aged and recent)


def doc_decide(app: dict, a: dict, engine, tables, reason_table) -> dict:
    """C3-C6, M2 and M5 on the engine's attribute values and configured tables."""
    rank = {code: i for i, (code, _attrs) in enumerate(reason_table)}
    code_of = {attr: code for code, attrs in reason_table for attr in attrs}
    out = {"application_id": app["application_id"]}
    policy = next((k for k, rule in DOC_POLICY if rule(a, app)), None)
    if doc_unscorable(app):
        out.update(decision="decline", score=None, line=0, reasons=[policy or "U1"])
        return out
    seg = engine.segment(a)
    card = tables.SCORECARDS[seg]
    total = card["constant"]
    short = []
    for attr, (edges, points, missing) in card["attributes"].items():
        v = a[attr]
        got = missing if v is None else points[bisect.bisect_left(edges, v)]
        total += got
        gap = max([*points, missing]) - got
        if gap > 0:
            short.append((-gap, rank[code_of[attr]], code_of[attr]))
    score = min(850, max(300, total))
    codes = []
    for _g, _r, code in sorted(short):
        if code not in codes:
            codes.append(code)
    if policy:
        out.update(
            decision="decline", score=score, line=0, reasons=[policy] + codes[:3]
        )
        return out
    approve, refer = tables.CUTOFFS[seg]
    out.update(score=score, line=0, reasons=codes[:4])
    if score >= approve:
        income = app["annual_income"]
        table = tables.LINE_TABLE[sum(score >= e for e in tables.SCORE_BANDS)][
            sum(income >= e for e in tables.INCOME_BANDS)
        ]
        headroom = (income // 12) * tables.HEADROOM_PERCENT // 100 - a["IN03"]
        cap = 25 * headroom if headroom > 0 else 0
        line = min(table, cap) // 100 * 100
        if line < 500:
            out.update(decision="refer")
        else:
            out.update(decision="approve", line=line)
    elif score >= refer:
        out.update(decision="refer")
    else:
        out.update(decision="decline")
    return out


def profile(opened: str, reported: str, marks: dict | None = None) -> str:
    """24 profile characters, position 1 the month of `reported`; B before the opening month."""
    o, r_ = day(opened), day(reported)
    out = []
    for k in range(24):
        y, m = divmod(r_.year * 12 + r_.month - 1 - k, 12)
        if (y, m + 1) < (o.year, o.month):
            out.append("B")
        else:
            out.append((marks or {}).get(k + 1, "0"))
    return "".join(out)


def trade(opened, reported, **kw) -> dict:
    portfolio = kw.get("portfolio", "R")
    t = {
        "creditor_type": kw.get("creditor", "BC"),
        "portfolio_type": portfolio,
        "account_type": kw.get("account", "18"),
        "ecoa": kw.get("ecoa", "1"),
        "date_opened": opened,
        "date_reported": reported,
        "date_closed": None,
        "date_first_delinquency": None,
        "date_last_payment": reported,
        "credit_limit": kw.get("limit", 5000),
        "highest_credit": kw.get("high", 2000),
        "balance": kw.get("balance", 0),
        "amount_past_due": kw.get("past_due", 0),
        "scheduled_payment": kw.get("payment", 25),
        "terms": "REV" if portfolio in ("R", "C", "O") else "60",
        "account_status": kw.get("status", "11"),
        "payment_rating": None,
        "payment_profile": profile(opened, reported, kw.get("marks")),
        "compliance_condition": None,
        "special_comment": None,
    }
    if kw.get("status", "11") in ("71", "78") and t["date_first_delinquency"] is None:
        t["date_first_delinquency"] = reported
    return t


def application(app_id, pull, trades, **kw) -> dict:
    return {
        "application_id": app_id,
        "application_date": pull,
        "pull_date": pull,
        "annual_income": kw.get("income", 60000),
        "product": "classic",
        "bureau": {
            "trades": list(trades),
            "inquiries": list(kw.get("inquiries", [])),
            "collections": list(kw.get("collections", [])),
            "bankruptcies": list(kw.get("bankruptcies", [])),
            "alerts": list(kw.get("alerts", [])),
        },
    }


def check_rule_fixtures(engine, tables) -> None:
    E = engine
    P = E.parse
    # C1: the examples of the text
    check(
        "C1: one month before 31 March is 28 February, 29 February in a leap year",
        E.months_back(P("2026-03-31"), 1) == (2026, 2, 28)
        and E.months_back(P("2028-03-31"), 1) == (2028, 2, 29),
    )
    pull = P("2026-07-15")
    check(
        "C1: opened exactly 12 months before is 12 months old and in the last 12 months",
        E.age_months(P("2025-07-15"), pull) == 12
        and E.in_last(P("2025-07-15"), pull, 12),
    )
    check(
        "C1: opened the day before is also 12 months old and not in the last 12 months",
        E.age_months(P("2025-07-14"), pull) == 12
        and not E.in_last(P("2025-07-14"), pull, 12),
    )
    pull = P("2026-08-31")
    check(
        "C1: month end: 28 February is 6 months before 31 August, the 27th is not in the window",
        E.age_months(P("2026-02-28"), pull) == 6
        and E.in_last(P("2026-02-28"), pull, 6)
        and E.age_months(P("2026-02-27"), pull) == 6
        and not E.in_last(P("2026-02-27"), pull, 6)
        and E.age_months(P("2026-03-01"), pull) == 5,
    )
    pull = P("2026-09-15")
    check(
        "C1: six and a half months is 6 months old; six months less a day is 5",
        E.age_months(P("2026-03-01"), pull) == 6
        and E.age_months(P("2026-03-15"), pull) == 6
        and E.age_months(P("2026-03-16"), pull) == 5,
    )
    check(
        "C1: leap day: 29 February 2024 is 11 months old on 28 February 2025, 12 on 1 March",
        E.age_months(P("2024-02-29"), P("2025-02-28")) == 11
        and E.age_months(P("2024-02-29"), P("2025-03-01")) == 12
        and E.months_back(P("2028-02-29"), 12) == (2027, 2, 28),
    )
    # C1 profile months: position 13 of a trade reported in the pull month is in the last 12
    pull_s, rep = "2026-07-31", "2026-07-10"
    inside = application("c1-a", pull_s, [trade("2022-01-05", rep, marks={13: "1"})])
    outside = application("c1-b", pull_s, [trade("2022-01-05", rep, marks={14: "1"})])
    since = application("c1-c", pull_s, [trade("2022-01-05", rep, marks={3: "1"})])
    check(
        "C1: a profile month is in the last 12 months by calendar month",
        E.attributes(inside)["DL02"] == 1 and E.attributes(outside)["DL02"] == 0,
    )
    check(
        "C1: months since a profile month count calendar months to the pull month",
        E.attributes(since)["DL05"] == 2,
    )
    # C2: rounding half up, the utilisation base, and comparisons on the rounded percent
    check(
        "C2: 2.5% becomes 3%, 0.5% becomes 1%, 74.5% becomes 75%",
        E.pct(1, 40) == 3 and E.pct(1, 200) == 1 and E.pct(149, 200) == 75,
    )
    rnd = random.Random(20191001)
    pairs = [(rnd.randint(0, 10**7), rnd.randint(1, 10**7)) for _ in range(20000)]
    pairs += [(n, d) for d in range(1, 201) for n in range(2 * d + 1)]
    bad = [(n, d) for n, d in pairs if E.pct(n, d) != doc_pct(n, d)]
    check("C2: whole-percent rounding on 60,000 ratios", not bad, str(bad[:3]))

    def card(limit, high, balance):
        return trade(
            "2020-01-01", "2026-07-10", limit=limit, high=high, balance=balance
        )

    a = E.attributes(application("c2-a", pull_s, [card(0, 1000, 500)]))
    b = E.attributes(application("c2-b", pull_s, [card(None, None, 500)]))
    check(
        "C2: a zero credit limit falls back to the highest credit",
        a["BC06"] == 50 and a["BC05"] == 50,
        f"{a['BC05']} {a['BC06']}",
    )
    check(
        "C2: a trade without limit or highest credit is left out of utilisation",
        b["BC05"] is None and b["BC06"] is None and b["RV03"] is None,
    )
    over = [
        E.attributes(application("c2-c", pull_s, [card(200, 200, bal)]))["BC07"]
        for bal in (150, 151)
    ]
    big = E.attributes(application("c2-d", pull_s, [card(2000, 2000, 1509)]))["BC07"]
    check(
        "C2: over 75% is read on the rounded percent (75.5% counts, 75.45% does not)",
        over == [0, 1] and big == 0,
        f"{over} {big}",
    )
    at50 = [
        E.attributes(application("c2-e", pull_s, [card(lim, lim, bal)]))["RV06"]
        for lim, bal in ((200, 99), (2000, 989))
    ]
    check(
        "C2: 50% or more is read on the rounded percent (49.5% counts, 49.45% does not)",
        at50 == [1, 0],
        str(at50),
    )
    # C3: the score's range
    saved = dict(tables.SCORECARDS)
    try:
        for seg in saved:
            tables.SCORECARDS[seg] = {
                "constant": 900,
                "attributes": {"AT01": ((2, 5), (10, 20, 30), -700)},
            }
        hi = E.score_file({"AT01": 1}, next(iter(saved)))[0]
        lo = E.score_file({"AT01": None}, next(iter(saved)))[0]
    finally:
        tables.SCORECARDS.update(saved)
    check("C3: the score is limited to 300-850", hi == 850 and lo == 300, f"{hi} {lo}")
    # C4: ranking, ties by the reason table, one code once, at most four
    rows = [
        (20, "AT05"),
        (20, "BC05"),
        (15, "DL02"),
        (15, "DL10"),
        (10, "IQ01"),
        (5, "TR03"),
        (0, "AT01"),
    ]
    check(
        "C4: ties follow the reason table, a shared code once, four at most",
        E.reason_list(rows, 4) == ["07", "13", "11", "12"],
        str(E.reason_list(rows, 4)),
    )
    check(
        "C4: three places after a policy code; none for attributes at their maximum",
        E.reason_list(rows, 3) == ["07", "13", "11"]
        and E.reason_list([(0, "AT01"), (0, "BC05")], 4) == []
        and E.reason_list([(3, "TR03"), (0, "AT01")], 4) == ["31"],
    )
    # C5, C4, M2, M5 on whole applications
    old = "2019-02-11"

    def decide(app):
        return E.decide(app)

    young = application(
        "m5-a", "2026-08-31", [trade("2026-05-02", "2026-08-20")], income=5000
    )
    got = decide(young)
    check(
        "C4/C5: an unscorable file a policy rule declines has its policy code alone, no score",
        got["decision"] == "decline"
        and got["score"] is None
        and got["line"] == 0
        and got["reasons"] == ["K7"],
        str(got),
    )
    got = decide(dict(young, annual_income=50000))
    check(
        "C4/C5: an unscorable file otherwise gets U1 alone and no score",
        got["decision"] == "decline"
        and got["score"] is None
        and got["reasons"] == ["U1"],
        str(got),
    )
    pull_s = "2026-08-31"

    def scorable(app_id, **kw):
        trades = kw.pop("trades", [])
        base = [
            trade(old, "2026-08-20", balance=1200, limit=6000),
            trade(
                "2020-06-01",
                "2026-08-15",
                creditor="AU",
                portfolio="I",
                account="00",
                limit=None,
                high=24000,
                balance=9000,
                payment=kw.pop("payment", 410),
            ),
        ]
        return application(app_id, pull_s, base + trades, **kw)

    def policy_of(app):
        out = decide(app)
        return out["reasons"][0] if out["decision"] == "decline" else None, out

    checks = {
        "K7 at 9,999 of income": (scorable("m5-k7", income=9999), "K7"),
        "K6 on a fraud alert": (scorable("m5-k6", alerts=["fraud_initial"]), "K6"),
        "K6 before K7": (
            scorable("m5-k6k7", alerts=["fraud_extended"], income=9000),
            "K6",
        ),
        "K5 at a ratio of 64.5% (rounds to 65%)": (
            scorable("m5-k5", income=12000, payment=645 - 25),
            "K5",
        ),
        "K3 at $2,500 past due": (
            scorable(
                "m5-k3",
                trades=[
                    trade(
                        old,
                        "2026-08-20",
                        status="71",
                        balance=4000,
                        past_due=2500,
                        marks={1: "1"},
                    )
                ],
            ),
            "K3",
        ),
        "K2 on two trades past due": (
            scorable(
                "m5-k2",
                trades=[
                    trade(
                        old,
                        "2026-08-20",
                        status="71",
                        balance=900,
                        past_due=60,
                        marks={1: "1"},
                    ),
                    trade(
                        old,
                        "2026-08-21",
                        status="71",
                        balance=800,
                        past_due=40,
                        marks={1: "1"},
                    ),
                ],
            ),
            "K2",
        ),
        "K4 at $1,000 unpaid in collection": (
            scorable(
                "m5-k4",
                collections=[
                    {
                        "original_creditor_class": "medical",
                        "original_amount": 1500,
                        "balance": 1000,
                        "status": "unpaid",
                        "date_first_delinquency": "2024-01-10",
                        "date_assigned": "2024-06-10",
                        "date_reported": "2026-08-01",
                    }
                ],
            ),
            "K4",
        ),
        "K1 on a filing exactly 24 months before the pull": (
            scorable(
                "m5-k1",
                bankruptcies=[
                    {
                        "chapter": 7,
                        "filed": "2024-08-31",
                        "discharged": None,
                        "dismissed": None,
                    }
                ],
            ),
            "K1",
        ),
    }
    for name, (app, want) in checks.items():
        code, out = policy_of(app)
        check(
            f"M5: {name}",
            code == want
            and isinstance(out["score"], int)
            and out["line"] == 0
            and 1 <= len(out["reasons"]) <= 4
            and out["reasons"][1:]
            == [c for c in out["reasons"][1:] if not c.startswith("K")],
            str(out),
        )
    near = {
        "no K7 at 10,000 of income": scorable("m5-n7", income=10000),
        "no K5 at a ratio of 64.4%": scorable("m5-n5", income=12000, payment=644 - 25),
        "no K1 on a filing a day earlier": scorable(
            "m5-n1",
            bankruptcies=[
                {
                    "chapter": 7,
                    "filed": "2024-08-30",
                    "discharged": None,
                    "dismissed": None,
                }
            ],
        ),
    }
    for name, app in near.items():
        code, out = policy_of(app)
        check(f"M5: {name}", code is None or not code.startswith("K"), str(out))

    # M2: the six-month lines, read as in C1, and which trades count
    def one(opened, reported, ecoa="1"):
        return application("m2", "2026-08-31", [trade(opened, reported, ecoa=ecoa)])

    check(
        "M2: oldest trade aged exactly 6 months (month end) is scorable, a day younger is not",
        not E.unscorable(one("2026-02-28", "2026-08-20"))
        and E.unscorable(one("2026-03-01", "2026-08-20")),
    )
    check(
        "M2: newest report exactly 6 months before the pull counts, a day earlier does not",
        not E.unscorable(one(old, "2026-02-28"))
        and E.unscorable(one(old, "2026-02-27")),
    )
    check(
        "M2: authorised-user trades count; terminated trades do not",
        not E.unscorable(one(old, "2026-08-20", ecoa="3"))
        and E.unscorable(one(old, "2026-08-20", ecoa="T")),
    )
    # C6: the line arithmetic
    income = 200000
    monthly = income // 12
    base = monthly * tables.HEADROOM_PERCENT // 100
    app = {"annual_income": income}
    table_line = tables.LINE_TABLE[-1][-1]
    lines = {
        pay: E.line_for(app, {"IN03": pay}, 850)
        for pay in (base, base + 34, base - 20, base - 19, base - 23, 0)
    }
    check(
        "C6: headroom 0 or less gives 0; the cap is 25 times the headroom, rounded down to $100",
        lines[base] == 0
        and lines[base + 34] == 0
        and lines[base - 20] == 500
        and lines[base - 19] == 400
        and lines[base - 23] == 500
        and lines[0] == min(table_line, 25 * base) // 100 * 100,
        str(lines),
    )
    check(
        "C6/M4: the stated constants (25 times headroom, $500 minimum, U1)",
        tables.LINE_PER_PAYMENT_DOLLAR == 25
        and tables.MIN_LINE == 500
        and tables.UNSCORABLE_CODE == "U1",
    )
    check(
        "M1/M4: the engine's attribute codes and reason table are the document's",
        tables.ATTRIBUTE_CODES == doc_attribute_codes()
        and [(c, tuple(a)) for c, a in tables.REASON_TABLE] == doc_reason_table(),
    )


# One application whose 64 attribute values are worked out by hand from M1, C1, C2 and the
# reference readings (pull 31 August 2026; an application date a few days later, which C1 says
# never counts).
def _t(
    ecoa,
    creditor,
    portfolio,
    account,
    opened,
    reported,
    closed,
    limit,
    high,
    balance,
    past_due,
    payment,
    status,
    rating,
    profile,
    compliance=None,
):
    return {
        "creditor_type": creditor,
        "portfolio_type": portfolio,
        "account_type": account,
        "ecoa": ecoa,
        "date_opened": opened,
        "date_reported": reported,
        "date_closed": closed,
        "date_first_delinquency": None,
        "date_last_payment": None,
        "credit_limit": limit,
        "highest_credit": high,
        "balance": balance,
        "amount_past_due": past_due,
        "scheduled_payment": payment,
        "terms": "REV" if portfolio in "RCO" else "60",
        "account_status": status,
        "payment_rating": rating,
        "payment_profile": profile,
        "compliance_condition": compliance,
        "special_comment": None,
    }


HAND_APP = {
    "application_id": "hand-1",
    "application_date": "2026-09-05",
    "pull_date": "2026-08-31",
    "annual_income": 72000,
    "product": "classic",
    "bureau": {
        "trades": [
            _t(
                "1",
                "BC",
                "R",
                "18",
                "2015-03-10",
                "2026-08-20",
                None,
                10000,
                6000,
                3000,
                0,
                75,
                "11",
                None,
                "0" * 24,
            ),
            _t(
                "1",
                "CU",
                "R",
                "18",
                "2025-03-01",
                "2026-08-25",
                None,
                2000,
                1000,
                1600,
                0,
                40,
                "11",
                None,
                "0" * 18 + "B" * 6,
            ),
            _t(
                "2",
                "AU",
                "I",
                "00",
                "2023-01-05",
                "2026-08-15",
                None,
                None,
                24000,
                12000,
                450,
                450,
                "71",
                None,
                "1" + "0" * 23,
            ),
            _t(
                "3",
                "BC",
                "R",
                "18",
                "2008-06-01",
                "2026-08-10",
                None,
                5000,
                2000,
                0,
                0,
                0,
                "11",
                None,
                "E" * 24,
            ),
            _t(
                "1",
                "MT",
                "M",
                "26",
                "2019-04-01",
                "2026-08-01",
                None,
                None,
                200000,
                170000,
                0,
                1200,
                "11",
                None,
                "0" * 24,
            ),
            _t(
                "1",
                "RT",
                "R",
                "07",
                "2020-02-02",
                "2026-07-30",
                None,
                0,
                800,
                400,
                0,
                25,
                "11",
                None,
                "0021" + "0" * 20,
            ),
            _t(
                "1",
                "FN",
                "I",
                "01",
                "2021-05-05",
                "2024-05-05",
                "2024-05-05",
                None,
                6000,
                0,
                0,
                0,
                "13",
                "0",
                "0" * 24,
            ),
            _t(
                "T",
                "BC",
                "R",
                "18",
                "2005-01-01",
                "2026-08-01",
                None,
                3000,
                1500,
                500,
                0,
                25,
                "11",
                None,
                "0" * 24,
            ),
            _t(
                "1",
                "BC",
                "R",
                "18",
                "2016-01-01",
                "2025-03-31",
                None,
                1000,
                1200,
                900,
                900,
                0,
                "97",
                "L",
                "L654321" + "0" * 17,
            ),
            _t(
                "1",
                "FN",
                "I",
                "01",
                "2022-10-10",
                "2026-08-05",
                None,
                None,
                5000,
                3000,
                320,
                160,
                "78",
                None,
                "21" + "0" * 22,
                "XB",
            ),
            _t(
                "1",
                "AU",
                "I",
                "3A",
                "2024-08-31",
                "2026-08-20",
                None,
                None,
                22000,
                15000,
                0,
                380,
                "11",
                None,
                "0" * 24,
            ),
            _t(
                "1",
                "BC",
                "C",
                "15",
                "2018-07-07",
                "2026-08-12",
                None,
                None,
                7000,
                2100,
                0,
                70,
                "11",
                None,
                "0" * 24,
            ),
        ],
        "inquiries": [
            {"date": "2025-08-31", "subscriber_type": "UT"},
            {"date": "2025-09-15", "subscriber_type": "MT"},
            {"date": "2026-01-10", "subscriber_type": "FN"},
            {"date": "2026-02-28", "subscriber_type": "BC"},
            {"date": "2026-03-01", "subscriber_type": "BC"},
            {"date": "2026-08-20", "subscriber_type": "AU"},
            {"date": "2026-08-30", "subscriber_type": "AU"},
        ],
        "collections": [
            {
                "original_creditor_class": "medical",
                "original_amount": 100,
                "balance": 100,
                "status": "unpaid",
                "date_first_delinquency": "2023-01-01",
                "date_assigned": "2024-08-31",
                "date_reported": "2026-06-01",
            },
            {
                "original_creditor_class": "telecom",
                "original_amount": 99,
                "balance": 99,
                "status": "unpaid",
                "date_first_delinquency": "2022-01-01",
                "date_assigned": "2022-06-01",
                "date_reported": "2023-01-01",
            },
            {
                "original_creditor_class": "utility",
                "original_amount": 400,
                "balance": 0,
                "status": "paid",
                "date_first_delinquency": "2021-01-01",
                "date_assigned": "2021-06-01",
                "date_reported": "2022-01-01",
            },
        ],
        "bankruptcies": [
            {
                "chapter": 7,
                "filed": "2019-03-01",
                "discharged": "2019-07-01",
                "dismissed": None,
            },
        ],
        "alerts": ["consumer_statement"],
    },
}

# Worked out by hand: own = every trade but the terminated one (an authorised-user trade is the
# applicant's); open = own, no closing date, not a write-off; disputed trades (XB, XC) left out
# of the delinquency attributes; mortgages left out of TR03; and so on (see the build notes).
HAND_VALUES = {
    "AT01": 11,
    "AT02": 9,
    "AT03": 0,
    "AT04": 0,
    "AT05": 218,
    "AT06": 17,
    "AT07": 83,
    "AT08": 8,
    "AT09": 64,
    "AT10": 3,
    "AT11": 1,
    "AT12": 1,
    "BC01": 2,
    "BC02": 0,
    "BC03": 3000,
    "BC04": 15000,
    "BC05": 20,
    "BC06": 30,
    "BC07": 0,
    "BC08": 127,
    "BC09": 1,
    "BC10": 3000,
    "RV01": 4,
    "RV02": 5000,
    "RV03": 28,
    "RV04": 3,
    "RV05": 1,
    "RV06": 2,
    "IN01": 30000,
    "IN02": 59,
    "IN03": 2400,
    "IN04": 2,
    "IN05": 0,
    "IN06": 24,
    "DL01": 1,
    "DL02": 2,
    "DL03": 2,
    "DL04": 1,
    "DL05": 0,
    "DL06": 17,
    "DL07": 7,
    "DL08": 1670,
    "DL09": 1,
    "DL10": 3,
    "DL11": 78,
    "CO01": 1,
    "CO02": 1,
    "CO03": 199,
    "CO04": 24,
    "PR01": 1,
    "PR02": 89,
    "PR03": 0,
    "IQ01": 3,
    "IQ02": 5,
    "IQ03": 0,
    "IQ04": 2,
    "FL01": 1,
    "FL02": 0,
    "FL03": 0,
    "TR01": 9,
    "TR02": 207100,
    "TR03": 75800,
    "TR04": 40,
    "TR05": 8,
}


def check_attribute_reader(engine, tables) -> None:
    reader_mod = load_file(
        "attributes_reader", TASK / "checks" / "attributes_reader.py"
    )
    # the engine's readings (RULES) and the codes its code tables fix (STATED)
    reader = reader_mod.Reader({**engine.RULES, **getattr(engine, "STATED", {})})
    engine_vals = engine.attributes(HAND_APP)
    reader_vals = reader.attributes(HAND_APP)
    check(
        "attributes: the hand-worked values cover all 64 codes of M1",
        tuple(sorted(HAND_VALUES)) == tuple(sorted(doc_attribute_codes())),
    )
    for code in doc_attribute_codes():
        want = HAND_VALUES.get(code)
        check(
            f"attributes: {code} of the hand-worked application",
            engine_vals.get(code) == want and reader_vals.get(code) == want,
            f"hand {want} engine {engine_vals.get(code)} reader {reader_vals.get(code)}",
        )
    skipped = sorted(set(doc_attribute_codes()) - set(reader_vals))
    print("attributes the second reader skips:", skipped or "none")
    # M2: the segments in the document's order, the first whose criteria hold applies
    m2 = re.findall(
        r"^\d\. (.+)$",
        (DOCS / "model-2019.md")
        .read_text()
        .split("## M2.")[1]
        .split("**Unscorable")[0],
        re.MULTILINE,
    )
    names = [n for n, _t in tables.SEGMENT_RULES]
    check(
        "M2: the engine checks the segments in the document's order",
        [x.lower().replace(" ", "_") for x in m2] == names,
        f"{m2} {names}",
    )
    check(
        "M2: the hand-worked application falls in the first segment whose criteria hold",
        engine.segment(engine_vals)
        == next(n for n, test in tables.SEGMENT_RULES if test(engine_vals))
        == "recent_serious_delinquency",
    )
    # the second reader against the engine on every staged file
    differ: dict = {}
    n = 0
    for _src, app, _expected in staged_files():
        n += 1
        a, b = engine.attributes(app), reader.attributes(app)
        for code in a:
            if a[code] != b.get(code):
                differ.setdefault(code, app["application_id"])
    check(
        f"attributes: a second reader matches the engine on all 64 attributes of {n:,} staged "
        "files",
        n > 0 and not differ,
        str(dict(list(differ.items())[:5])),
    )


def staged_files():
    """(source, application, expected result) of every staged private application and logged
    decision."""
    private = TASK / "tests" / "private"
    gold = (private / "gold.jsonl").read_text().splitlines()
    with lzma.open(private / "applications.jsonl.xz", "rt") as f:
        for line, g in zip(f, gold):
            yield "private", json.loads(line), json.loads(g)
    log = TASK / "environment" / "data" / "decisions-2022-2025.jsonl.xz"
    with lzma.open(log, "rt") as f:
        for line in f:
            row = json.loads(line)
            yield "log", row["application"], row["result"]


def check_independent(engine, tables) -> None:
    reason_table = doc_reason_table()
    n = {"private": 0, "log": 0}
    differ = {"private": [], "log": []}
    stale = {"private": [], "log": []}
    calendar_pairs = 0
    calendar_bad = []
    for src, app, expected in staged_files():
        n[src] += 1
        a = engine.attributes(app)
        mine = doc_decide(app, a, engine, tables, reason_table)
        if mine != engine.decide(app):
            differ[src].append(app["application_id"])
        if mine != expected:
            stale[src].append(app["application_id"])
        pull_s = app["pull_date"]
        pull, epull = day(pull_s), engine.parse(pull_s)
        dates = [t["date_opened"] for t in app["bureau"]["trades"]]
        dates += [t["date_reported"] for t in app["bureau"]["trades"]]
        dates += [q["date"] for q in app["bureau"]["inquiries"]]
        dates += [c["date_assigned"] for c in app["bureau"]["collections"]]
        dates += [b["filed"] for b in app["bureau"]["bankruptcies"]]
        for text in dates:
            x, ex = day(text), engine.parse(text)
            calendar_pairs += 1
            ok = engine.age_months(ex, epull) == doc_age(x, pull) and all(
                engine.in_last(ex, epull, k) == doc_in_last(x, pull, k)
                for k in (3, 6, 12, 24)
            )
            if not ok and len(calendar_bad) < 3:
                calendar_bad.append((pull_s, text))
    check(
        f"C1: ages and windows agree with the calendar on {calendar_pairs:,} staged dates",
        not calendar_bad and calendar_pairs > 0,
        str(calendar_bad),
    )
    for src in ("private", "log"):
        check(
            f"C3-C6/M2/M5: a reader of the stated rules matches the engine on all "
            f"{n[src]:,} {src} files",
            n[src] > 0 and not differ[src],
            f"{len(differ[src])} differ, e.g. {differ[src][:3]}",
        )
        check(
            f"C3-C6/M2/M5: the reader matches every staged expected result ({src})",
            n[src] > 0 and not stale[src],
            f"{len(stale[src])} differ, e.g. {stale[src][:3]}",
        )


def check_rules() -> None:
    engine, tables = load_engine()
    check_rule_fixtures(engine, tables)
    check_attribute_reader(engine, tables)
    check_independent(engine, tables)


# --- the staged reference, empty delivery and stubs ---------------------------------------------


def check_staged() -> None:
    rows = [x for x in (TASK / "STAGED_SHA256.txt").read_text().split("\n") if x]
    bad = []
    for row in rows:
        digest, size, rel = row.split("  ")
        data = (TASK / rel).read_bytes()
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            bad.append(rel)
    check(
        f"staged: all {len(rows)} staged files match STAGED_SHA256.txt",
        len(rows) == 11 and not bad,
        str(bad),
    )


def check_full() -> None:
    check_staged()
    private = TASK / "tests" / "private"
    with lzma.open(private / "applications.jsonl.xz", "rt") as f:
        apps = [x for x in f.read().splitlines() if x]
    gold = [
        json.loads(x) for x in (private / "gold.jsonl").read_text().splitlines() if x
    ]
    tags = [
        json.loads(x) for x in (private / "tags.jsonl").read_text().splitlines() if x
    ]
    b = json.loads((private / "baseline.json").read_text())["b"]
    fams = [t["family"] for t in tags]
    ids = [g["application_id"] for g in gold]
    work = Path(tempfile.mkdtemp(prefix="lcde-ref-"))
    shutil.copytree(TASK / "solution" / "engine", work / "engine")
    (work / "engine" / "decide").chmod(0o644)
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    def run(lines, seed="0"):
        return subprocess.run(
            [sys.executable, str(work / "engine" / "decide")],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            cwd=work,
            env=dict(env, PYTHONHASHSEED=seed),
            timeout=1200,
            check=True,
        ).stdout

    t0 = time.time()
    run(apps[:1000])
    pace = time.time() - t0
    check(
        "reference: 1,000 applications well inside 60 s, started by the interpreter, "
        "without an execute bit",
        pace < 30,
        f"{pace:.1f}s",
    )
    t0 = time.time()
    run(apps[:1])
    one = time.time() - t0
    check("reference: one application, start-up included, well inside 10 s", one < 5)
    outs = {seed: run(apps, seed) for seed in ("0", "1")}
    check(
        "reference: the same bytes under PYTHONHASHSEED 0 and 1, equal to gold.jsonl",
        outs["0"] == outs["1"] == (private / "gold.jsonl").read_text(),
    )
    # through the runner's own reading of the output, batch by batch
    out_path = work / "out"
    results: list = [None] * len(apps)
    extra_seen = False
    lines_all = outs["0"].split("\n")
    for b0 in range(0, len(apps), runner.BATCH):
        b1 = min(b0 + runner.BATCH, len(apps))
        out_path.write_text("\n".join(lines_all[b0:b1]) + "\n")
        got, extra = runner.read_output(str(out_path), b1 - b0)
        extra_seen = extra_seen or extra
        for k, line in enumerate(got):
            results[b0 + k] = runner.parse(line, ids[b0 + k])
    raw = scoring.raw_reward(gold, results, fams)["raw"]
    value = round(min(1.0, scoring.reward(raw, b)), 6)
    check(
        "reference: reward 1 through the runner's reading (each run ends with a newline)",
        value == 1.0 and not extra_seen,
        f"{value} raw {raw}",
    )
    out_path.write_text("\n".join(lines_all[:200]) + "\n" + "done\n")
    got, extra = runner.read_output(str(out_path), 200)
    worse = list(results)
    if extra:
        worse[:200] = [None] * 200
    raw2 = scoring.raw_reward(gold, worse, fams)["raw"]
    check(
        "reference plus one extra line: that run counts for nothing",
        extra and raw2 < raw and all(x is None for x in worse[:200]),
        f"{extra} {raw2}",
    )
    none = scoring.reward(scoring.raw_reward(gold, [None] * len(gold), fams)["raw"], b)
    check("empty delivery: reward 0", none == 0.0, str(none))
    check_full_verify(private, work / "engine", env)
    stubs = json.loads((private / "baseline.json").read_text()).get("stubs_raw", {})
    check(
        "baseline: b is the best recorded stub plus 0.005, so every stub scores 0",
        stubs and abs(b - round(max(stubs.values()) + 0.005, 6)) < 1e-9,
        f"b {b} stubs {stubs}",
    )
    shutil.rmtree(work)


def check_full_verify(private: Path, engine_dir: Path, env: dict) -> None:
    """The whole check (tests/verify.py) on the staged private set: the reference's runs are made
    here as this user, through the runner's own reading of each run's output; then an empty
    delivery. Both must write score_raw.json that gives their reward.txt."""
    verify = load_file("verify_full", TASK / "tests" / "verify.py")
    base = Path(tempfile.mkdtemp(prefix="lcde-full-"))
    tree = base / "engine"
    shutil.copytree(engine_dir, tree)
    collect = load_file("collect_full", TASK / "environment" / "collect" / "collect")
    collect.TREE = str(tree)
    listed = {"state": "listed", "reason": None, "entries": collect.listing()}
    (base / "manifest.json").write_text(json.dumps(listed))
    verify.LOGS = base / "logs"
    verify.MANIFEST = base / "manifest.json"
    verify.PRIVATE = private
    verify.WORK = base / "work"
    verify.ARRIVED = base / "work" / "arrived"
    verify.TREE = tree

    def run_here(program, lines_, seconds):
        out_path = base / "out"
        t0 = time.monotonic()
        with open(out_path, "wb") as out:
            subprocess.run(
                [sys.executable, program],
                input=("\n".join(lines_) + "\n").encode(),
                stdout=out,
                cwd=base,
                env=dict(env, PYTHONHASHSEED="0"),
                timeout=seconds + 30,
                check=True,
            )
        got, extra = runner.read_output(str(out_path), len(lines_))
        ran = time.monotonic() - t0
        return ([], "malformed output", ran) if extra else (got, "finished", ran)

    saved = (os.chown, runner.run_once, runner.PYTHON)
    try:
        os.chown = lambda *a, **k: None
        runner.PYTHON = sys.executable
        runner.run_once = run_here
        verify.main()
        ok, detail = score_raw_matches(verify.LOGS, 1.0)
        check(
            "score_raw: the staged reference, through the whole check, writes score_raw 1 "
            "and reward 1",
            ok and (verify.LOGS / "reward.txt").read_text().strip() == "1.0",
            detail,
        )
        (base / "manifest.json").write_text(
            json.dumps(
                {"state": "missing", "reason": "/app/engine was empty", "entries": []}
            )
        )
        verify.main()
        ok, detail = score_raw_matches(verify.LOGS, 0.0)
        check(
            "score_raw: an empty delivery, through the whole check, writes score_raw 0 and "
            "reward 0",
            ok and (verify.LOGS / "reward.txt").read_text().strip() == "0.0",
            detail,
        )
    finally:
        os.chown, runner.run_once, runner.PYTHON = saved
        shutil.rmtree(base, ignore_errors=True)


def main() -> int:
    check_scoring()
    check_runner()
    check_runner_io()
    check_verify_end_to_end()
    check_collect()
    check_collect_limits()
    check_arrival_install()
    check_rescore()
    check_visible_text()
    if "--rules" in sys.argv or "--full" in sys.argv:
        check_rules()
    if "--full" in sys.argv:
        check_full()
    failed = [x for x in RESULTS if not x[1]]
    for name, ok, detail in RESULTS:
        print(
            ("PASS " if ok else "FAIL ")
            + name
            + (f"  [{detail}]" if detail and not ok else "")
        )
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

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
    check(
        "scoring: prefix of [13,07,X] against [13,07,12,24] is 2",
        scoring.prefix(["13", "07", "99"], ["13", "07", "12", "24"]) == 2,
    )
    check(
        "scoring: a correctly short list matches in full",
        scoring.prefix(["U1"], ["U1"]) == 4,
    )
    check(
        "scoring: an extra code after a short list costs the padded places",
        scoring.prefix(["U1", "07"], ["U1"]) == 1,
    )
    check("scoring: order counts", scoring.prefix(["07", "13"], ["13", "07"]) == 0)
    bad = [
        dict(gold[0], score=True),
        dict(gold[1], reasons=["K5", "13", "07", "22", "01"]),
        dict(gold[2], application_id="zz"),
        {k: v for k, v in gold[3].items() if k != "score"},
    ]
    for i, b in enumerate(bad):
        check(
            f"scoring: malformed result {i} is not of the stated form",
            not scoring.valid(b, gold[i]["application_id"]),
        )
    parts = scoring.file_parts(gold[0], dict(gold[0], line=3400))
    check(
        "scoring: a wrong line on an approval earns no line credit",
        parts["line"] == 0 and parts["score"] == 1,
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
    fv = scoring.family_values(g2, const)
    check(
        "scoring: the majority decision alone earns D = 0", fv["D"] == 0.0, str(fv["D"])
    )
    check(
        "scoring: a family without approvals has L = 1",
        scoring.family_values(g2[:3], g2[:3])["L"] == 1.0,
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
            return behaviour(got)

        return run_once, calls

    def good(got):
        return [line(i) for i in got], "finished"

    saved = runner.run_once
    try:
        runner.run_once, calls = fake(good)
        res, rec = runner.run_all("p", apps, ids, 100)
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
        res, rec = runner.run_all("p", apps, ids, 100)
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
        res, rec = runner.run_all("p", apps, ids, 100)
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
        res, rec = runner.run_all("p", apps, ids, 100)
        check(
            "runner: an engine that grows past the memory limit still gets every result",
            all(x is not None for x in res) and rec["passed_over"] == 0,
            f"{rec}",
        )

        def short_clean(got):
            return [line(i) for i in got if i != "x3"], "finished"

        runner.run_once, calls = fake(short_clean)
        res, rec = runner.run_all("p", apps, ids, 100)
        check(
            "runner: a clean run that skips a line misaligns the rest of its batch",
            res[2] is not None
            and res[3] is None
            and res[4] is None
            and res[250] is not None,
        )

        def cannot_start(got):
            return [], "could not start: PermissionError"

        runner.run_once, calls = fake(cannot_start)
        res, rec = runner.run_all("p", apps, ids, 100)
        check(
            "runner: an engine that cannot start is run once",
            [c[0] for c in calls] == [200]
            and all(x is None for x in res)
            and rec["not_reached"] == 450,
            str(rec),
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
    check_independent(engine, tables)


# --- the staged reference, empty delivery and stubs ---------------------------------------------


def check_full() -> None:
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
    work = Path(tempfile.mkdtemp(prefix="lcde-ref-"))
    shutil.copytree(TASK / "solution" / "engine", work / "engine")
    t0 = time.time()
    subprocess.run(
        [str(work / "engine" / "decide")],
        input="\n".join(apps[:1000]) + "\n",
        capture_output=True,
        text=True,
        cwd=work,
        timeout=600,
        check=True,
    )
    pace = time.time() - t0
    check("reference: 1,000 applications well inside 60 s", pace < 30, f"{pace:.1f}s")
    proc = subprocess.run(
        [str(work / "engine" / "decide")],
        input="\n".join(apps) + "\n",
        capture_output=True,
        text=True,
        cwd=work,
        timeout=1200,
        check=True,
    )
    outs = [json.loads(x) for x in proc.stdout.splitlines()]
    raw = scoring.raw_reward(gold, outs, fams)["raw"]
    value = round(min(1.0, scoring.reward(raw, b)), 6)
    check("reference: reward 1", value == 1.0, f"{value} raw {raw}")
    none = scoring.reward(scoring.raw_reward(gold, [None] * len(gold), fams)["raw"], b)
    check("empty delivery: reward 0", none == 0.0, str(none))
    shutil.rmtree(work)


def main() -> int:
    check_scoring()
    check_runner()
    check_collect()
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

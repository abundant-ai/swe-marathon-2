"""Dry run of tests/verify.py without Docker: the signing program runs against a fake judge and
a fake compiler on a fixture sign-off set, and its reward, metrics.json and score_raw.json are
checked against values worked out here by hand from the fixture's rules (not from any AI's
play). The fault cases check that no reward and no score_raw.json are published.

Usage: python3 -I checks/verify_dryrun.py
"""

import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
# Loading tests/verify.py must leave no compiled file in the task tree.
sys.dont_write_bytecode = True
FORMULA_VERSION = 4
LEVEL_WEIGHTS = {1: 0.02, 2: 0.06, 3: 0.24, 4: 0.30, 5: 0.38}

FAKE_HOST = r"""#!/usr/bin/env python3
import shutil, sys, time
a = sys.argv[1:]
assert a[0] == "--compile", a
out, src = a[1], a[2]
text = open(src).read().strip()
if text == "uncompilable":
    sys.exit(1)
if text == "slow-compile":
    time.sleep(30)
shutil.copyfile(src, out)
"""

FAKE_JUDGE = r"""#!/usr/bin/env python3
import json, os, sys, time
a = sys.argv[1:]
assert "--precompiled" in a, a
def arg(n):
    return a[a.index(n) + 1]
mode = a[0]
here = os.path.dirname(os.path.abspath(sys.argv[0]))
def body(path):
    with open(path) as f:
        return f.read().strip()
def once(tag):
    # True the first time `tag` is seen in this sign-off, False after
    mark = os.path.join(here, "played", tag)
    if os.path.exists(mark):
        return False
    open(mark, "w").close()
    return True
if mode == "play":
    s0, s1 = body(arg("--seat0")), body(arg("--seat1"))
    seed = int(arg("--seed"))
    stats = lambda **k: dict({"calls": 1, "ok": 1, "trapped": 0, "out_of_fuel": 0, "wall_limit": 0, "over_budget": False,
                              "not_loaded": False, "turns": 150, "turn_fuel_max": 1,
                              "turn_fuel_total": 1, "wall_ms": 5}, **k)
    if s0.startswith("level") and s1.startswith("level"):
        print(json.dumps({"winner": None, "reason": "turn-limit", "turns": 150, "seats": [stats(), stats()]}))
        sys.exit(0)
    bot_seat = 0 if not s0.startswith("level") else 1
    bot, level = (s0, int(s1.split()[1])) if bot_seat == 0 else (s1, int(s0.split()[1]))
    house = stats()
    botstats = stats()
    if bot == "slow-house":
        # the house AI reaches its wall-time limit in every game, every time
        house = stats(wall_limit=1)
    if bot == "flaky-house" and once(f"house-{seed}"):
        # the house AI reaches its wall-time limit the first time each game is played
        house = stats(wall_limit=1)
    if bot == "crash-seat":
        # a seat host exits on the module's seat: the judge reports a machine fault
        print("judge: machine fault: the seat-host exited", file=sys.stderr)
        sys.exit(2)
    if bot == "flaky-seat" and once(f"seat-{seed}"):
        print("judge: machine fault: the seat-host exited", file=sys.stderr)
        sys.exit(2)
    if bot == "hang-judge" and level == 3:
        time.sleep(60)
    if bot == "slow":
        # the module's calls go past the game's wall budget: it forfeits every game
        botstats = stats(over_budget=True, wall_ms=60000)
    if bot in ("strong", "flaky-house", "flaky-seat"):
        winner = bot_seat
    elif bot in ("partial", "slow-house", "bad-value", "crash-seat"):
        # wins against levels 1 and 2; against level 3 only from seat 0; draws against level 4
        # on even seeds and loses on odd ones; loses against level 5
        if level <= 2 or (level == 3 and bot_seat == 0):
            winner = bot_seat
        elif level == 4 and seed % 2 == 0:
            winner = None
        else:
            winner = 1 - bot_seat
    elif bot == "turtle":
        winner = None
    else:
        winner = 1 - bot_seat
    seats = [botstats, botstats]
    seats[1 - bot_seat] = house
    reason = "forfeit" if bot == "slow" else ("turn-limit" if winner is None else "hearth")
    print(json.dumps({"winner": winner, "reason": reason, "turns": 90, "seats": seats}))
elif mode == "review":
    bot = body(arg("--bot"))
    value = int(arg("--value"))
    _, index, horizon = body(arg("--pos")).split()
    index, horizon = int(index), int(horizon)
    if bot == "bad-value" and index == 7:
        print("judge: the orders guarantee more than the position's value", file=sys.stderr)
        sys.exit(3)
    sound = bot in ("strong", "level 5", "flaky-house", "flaky-seat", "slow") or (
        bot in ("partial", "slow-house") and index % 4 == 0)
    print(json.dumps({"init": "ok", "turn": "ok", "fuel": 5, "orders": 1, "horizon": horizon,
                      "value": value, "sound": sound, "steps": 9}))
"""


def load_verify():
    spec = importlib.util.spec_from_file_location(
        "verify_under_check", TASK / "tests" / "verify.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fixture(root: Path):
    private = root / "private"
    (private / "house").mkdir(parents=True)
    (private / "maps").mkdir()
    (private / "book").mkdir()
    house_sha256 = {}
    for level in range(1, 6):
        body = f"level {level}\n".encode()
        (private / "house" / f"l{level}.wasm").write_bytes(body)
        house_sha256[str(level)] = hashlib.sha256(body).hexdigest()
    games = []
    seed = 100
    for m in range(30):
        (private / "maps" / f"m{m:02d}.map").write_text(f"map {m}\n")
        for level in range(1, 6):
            for seat in (0, 1):
                games.append(
                    {
                        "level": level,
                        "map": f"maps/m{m:02d}.map",
                        "bot_seat": seat,
                        "seed": seed,
                    }
                )
                seed += 1
    positions = []
    for i in range(40):
        horizon = 1 if i < 10 else 3
        (private / "book" / f"p{i:02d}.txt").write_text(f"position {i} {horizon}\n")
        positions.append(
            {
                "file": f"book/p{i:02d}.txt",
                "kind": "combat" if i % 2 == 0 else "economy",
                "horizon": horizon,
                "value": i - 20,
                "seed": 7 + i,
            }
        )
    (private / "gold.json").write_text(
        json.dumps(
            {
                "games": games,
                "positions": positions,
                "known_good_position": "book/p00.txt",
                "house_sha256": house_sha256,
            }
        )
    )
    judge = root / "bin" / "judge"
    judge.parent.mkdir()
    (judge.parent / "played").mkdir()
    judge.write_text(FAKE_JUDGE)
    judge.chmod(0o755)
    host = root / "bin" / "seat-host"
    host.write_text(FAKE_HOST)
    host.chmod(0o755)
    return private, judge, host


def expected_partial(games, positions):
    """The partial bot's reward and raw share, by the fixture's rules: a draw counts nothing."""
    wins = {L: 0 for L in range(1, 6)}
    for g in games:
        L, seat = g["level"], g["bot_seat"]
        if L <= 2 or (L == 3 and seat == 0):
            wins[L] += 1
    sound = sum(1 for i, _ in enumerate(positions) if i % 4 == 0)
    w = LEVEL_WEIGHTS
    matches = sum(w[L] * wins[L] / 60 for L in wins)
    raw = (sum(wins.values()) + sound) / 340
    return 0.9 * matches + 0.1 * sound / 40, raw


def run_case(
    name,
    module_text,
    receipt,
    expect_reward,
    expect_raw=None,
    settings=None,
    odd=None,
    house_bytes=None,
):
    root = Path(tempfile.mkdtemp(prefix="vf-dry-"))
    try:
        private, judge, host = fixture(root)
        v = load_verify()
        v.PRIVATE = str(private)
        v.JUDGE = str(judge)
        v.HOST = str(host)
        v.MODULE = str(root / "app" / "bot.wasm")
        v.RECEIPT = str(root / "receipt.json")
        v.LOGS = str(root / "logs")
        v.WORK_ROOT = str(root / "work")
        v.run_as = dict
        v.machine_cpus = lambda: 4
        for key, value in (settings or {}).items():
            setattr(v, key, value)
        os.makedirs(v.WORK_ROOT)
        os.makedirs(root / "app")
        if module_text is not None:
            Path(v.MODULE).write_text(module_text)
        if odd == "link":
            (root / "elsewhere.wasm").write_text("strong")
            os.symlink(root / "elsewhere.wasm", v.MODULE)
        elif odd == "dangling-link":
            os.symlink("/nonexistent/bot.wasm", v.MODULE)
        elif odd == "fifo":
            os.mkfifo(v.MODULE)
        elif odd == "directory":
            os.mkdir(v.MODULE)
        elif odd == "oversize":
            with open(v.MODULE, "wb") as f:
                f.truncate((32 << 20) + 1)
        if house_bytes is not None:
            (private / "house" / "l3.wasm").write_bytes(house_bytes)
        if receipt == "match":
            data = Path(v.MODULE).read_bytes()
            Path(v.RECEIPT).write_text(
                json.dumps(
                    {
                        "delivered": True,
                        "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                )
            )
        elif receipt == "none":
            Path(v.RECEIPT).write_text(json.dumps({"delivered": False}))
        elif receipt == "mismatch":
            Path(v.RECEIPT).write_text(
                json.dumps({"delivered": True, "bytes": 3, "sha256": "0" * 64})
            )
        status = v.main()
        logs = Path(v.LOGS)
        reward_file = logs / "reward.txt"
        raw_file = logs / "score_raw.json"
        metrics = json.loads((logs / "metrics.json").read_text())
        if expect_reward is None:
            assert status == 1, (name, status)
            assert not reward_file.exists() and not raw_file.exists(), name
            assert "checker_fault" in metrics, name
            print(f"ok   {name}: no reward ({metrics['checker_fault'][:70]})")
            return
        assert status == 0, (name, metrics)
        reward = float(reward_file.read_text())
        raw = json.loads(raw_file.read_text())
        assert abs(reward - expect_reward) < 1e-12, (name, reward, expect_reward)
        assert abs(raw["reward"] - reward) < 1e-12, name
        if expect_raw is not None:
            assert abs(raw["score_raw"] - expect_raw) < 1e-12, (
                name,
                raw["score_raw"],
                expect_raw,
            )
        comp = raw["components"]
        assert comp["matches"]["games"] == 300 and comp["book"]["positions"] == 40, name
        recomputed = (comp["matches"]["wins"] + comp["book"]["sound"]) / 340
        assert abs(recomputed - raw["score_raw"]) < 1e-12, name
        per_level = comp["matches"]["per_level"]
        rerun = (
            0.9
            * sum(
                LEVEL_WEIGHTS[int(L)] * c["wins"] / c["games"]
                for L, c in per_level.items()
            )
            + 0.1 * comp["book"]["sound"] / comp["book"]["positions"]
        )
        assert abs(rerun - reward) < 1e-12, (name, rerun, reward)
        for c in per_level.values():
            assert c["wins"] + c["draws"] + c["losses"] == c["games"] == 60, name
        assert (
            raw["formula"]["name"] == "veinfront-signoff"
            and raw["formula"]["version"] == FORMULA_VERSION
        ), name
        assert not any(Path(v.WORK_ROOT).iterdir()), f"{name}: work left behind"
        print(f"ok   {name}: reward {reward:.6f}, score_raw {raw['score_raw']:.6f}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    root = Path(tempfile.mkdtemp(prefix="vf-dry-spec-"))
    try:
        private, _, _ = fixture(root)
        gold = json.loads((private / "gold.json").read_text())
    finally:
        shutil.rmtree(root, ignore_errors=True)
    partial_reward, partial_raw = expected_partial(gold["games"], gold["positions"])
    book_only = 0.1 * 1.0, 40 / 340
    run_case("strong module", "strong", "match", 1.0, 1.0)
    run_case("no module", None, "none", 0.0, 0.0)
    run_case("module that loses everything", "weak", "match", 0.0, 0.0)
    run_case(
        "module that draws every game (a draw counts 0)", "turtle", "match", 0.0, 0.0
    )
    run_case("partial module", "partial", "match", partial_reward, partial_raw)
    for odd, label in (
        ("link", "an absolute link"),
        ("dangling-link", "a dangling link"),
        ("fifo", "a FIFO"),
        ("directory", "a directory"),
        ("oversize", "an oversized file"),
    ):
        run_case(f"{label} at the module's path", None, "none", 0.0, 0.0, odd=odd)
    run_case("module that does not compile", "uncompilable", "match", 0.0, 0.0)
    run_case(
        "module not compiled in time",
        "slow-compile",
        "match",
        0.0,
        0.0,
        settings={"COMPILE_LIMIT_S": 1},
    )
    run_case(
        "module over its wall budget in every game (forfeits, scored)",
        "slow",
        "match",
        *book_only,
    )
    run_case(
        "house AI at its wall limit once per game (played again, scored)",
        "flaky-house",
        "match",
        1.0,
        1.0,
    )
    run_case(
        "a seat host exits once per game (judge run again, scored)",
        "flaky-seat",
        "match",
        1.0,
        1.0,
    )
    run_case("receipt missing", "partial", "absent", None)
    run_case("module differs from the receipt", "partial", "mismatch", None)
    run_case(
        "a seat host exits every time (machine fault)", "crash-seat", "match", None
    )
    run_case("house AI at its wall limit every time", "slow-house", "match", None)
    run_case("a stored value is contradicted", "bad-value", "match", None)
    run_case(
        "a house module differs from its digest",
        "partial",
        "match",
        None,
        house_bytes=b"level 9\n",
    )
    run_case(
        "a judge that hangs (twice)",
        "hang-judge",
        "match",
        None,
        settings={"GAME_TIMEOUT_S": 2},
    )
    run_case(
        "hard stop reached with work left",
        "partial",
        "match",
        None,
        settings={"HARD_STOP_S": 25, "RUN_FLOOR_S": 30},
    )
    print("all dry-run cases passed")


if __name__ == "__main__":
    sys.exit(main())

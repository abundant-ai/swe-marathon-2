"""Signs off the delivered AI module, /app/bot.wasm, as /app/docs/SIGNOFF.md describes.

1. The module that arrived is compared with the receipt the collect step wrote on the working
   machine (size and SHA-256). A mismatch is a fault of the transfer, not of the module.
2. A known-good run first: house level 1 plays itself on the first sign-off map, and house
   level 5 answers the first blunder-book position. If either goes wrong, the checking machine
   is at fault and no reward is published.
3. Sign-off matches: the module plays each of the five house AIs on each of the 30 sign-off
   maps once from each seat, 300 games, each with its fixed seed, each in its own judge
   process (`judge play`). A win counts 1, a draw 1/2, a loss 0.
4. The blunder book: 40 positions, each a review turn in its own judge process (`judge
   review`), which plays the turn and checks the orders that stand against every reply the
   other side could give. Sound orders count 1.
5. reward = 0.9 * sum_L w_L * share_L + 0.1 * sum_k u_k * share_k, with the level weights
   w = (0.02, 0.04, 0.09, 0.30, 0.55) and the kind weights u = (combat 0.5, economy 0.5);
   share_L = points against level L / 60, share_k = sound positions of kind k / 20. Denominators are fixed: a game or position the module loses for any reason of its own
   counts 0.

Every game and position runs as the unprivileged user `vfrun`, from a fresh work directory,
with only the module, the opponent module and the map or position in it. What the module
cannot bring about (a judge or seat host that fails, a house AI that does not load or whose
host exits, a position whose stored value a reply contradicts, the transfer) publishes no
reward, only metrics.json with the reason.

Outputs in /logs/verifier: reward.txt, metrics.json and score_raw.json (the plain fraction of
games won and positions answered soundly, with the counts behind it and the reward formula).
"""

import concurrent.futures as cf
import hashlib
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
import time

PRIVATE = "/tests/private"
LIB = "/usr/local/lib/veinfront"
HOST = os.path.join(LIB, "seat-host")
JUDGE = os.path.join(LIB, "judge")
MODULE = "/app/bot.wasm"
RECEIPT = "/var/lib/veinfront/receipt.json"
LOGS = "/logs/verifier"
WORK_ROOT = "/srv/veinfront-signoff"
RUN_USER = "vfrun"
MODULE_LIMIT = 32 << 20

LEVEL_WEIGHTS = {1: 0.02, 2: 0.04, 3: 0.09, 4: 0.30, 5: 0.55}
KIND_WEIGHTS = {"combat": 0.5, "economy": 0.5}
MATCH_PART = 0.9
BOOK_PART = 0.1
GAMES_PER_LEVEL = 60
POSITIONS_PER_KIND = 20
FORMULA = {
    "name": "veinfront-signoff",
    "version": 1,
    "reward": "0.9 * sum_L w_L * points_L / 60 + 0.1 * sum_k u_k * sound_k / 20",
    "level_weights": {str(k): v for k, v in LEVEL_WEIGHTS.items()},
    "kind_weights": KIND_WEIGHTS,
}
GAME_TIMEOUT_S = 1800
REVIEW_TIMEOUT_S = 600
# The verifier's timeout_sec is 6,000 s; a game or position not started by this time means the
# machine is too slow to finish, and no reward is published.
DEADLINE_S = 5100
STARTED = time.monotonic()


class CheckerFault(Exception):
    """A fault of the checking machine or of this program: no reward is published."""


def read_regular(path, limit):
    """The bytes of a regular file (never through a link), None if it does not exist."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise CheckerFault(f"cannot open {path}: {e}") from e
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks, size = [], 0
        while size <= limit:
            b = os.read(fd, min(1 << 20, limit + 1 - size))
            if not b:
                break
            chunks.append(b)
            size += len(b)
        if size > limit:
            return None
        return b"".join(chunks)
    finally:
        os.close(fd)


def check_transfer():
    """Compares what arrived at MODULE with the collect-time receipt."""
    raw = read_regular(RECEIPT, 1 << 20)
    if raw is None:
        return {"receipt": "missing", "note": "transfer unverified"}
    try:
        receipt = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise CheckerFault(f"the collect receipt is not JSON: {raw[:200]!r}") from e
    if not isinstance(receipt, dict) or not isinstance(receipt.get("delivered"), bool):
        raise CheckerFault("the collect receipt has no delivered field")
    data = read_regular(MODULE, MODULE_LIMIT) if os.path.lexists(MODULE) else None
    if receipt["delivered"]:
        if data is None:
            raise CheckerFault("the receipt lists a delivered module, but none arrived")
        if len(data) != receipt.get("bytes") or hashlib.sha256(
            data
        ).hexdigest() != receipt.get("sha256"):
            raise CheckerFault("the module that arrived differs from the one delivered")
    elif data is not None:
        raise CheckerFault("a module arrived, but the receipt lists none as delivered")
    shown = {
        k: receipt.get(k) for k in ("moved_aside", "user_processes_left", "kill_rounds")
    }
    return dict(shown, receipt="matched", delivered=receipt["delivered"])


def run_as():
    """The process settings that make a judge run as the unprivileged run user."""
    pw = pwd.getpwnam(RUN_USER)
    return {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}


def machine_cpus():
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            quota, period = f.read().split()
            if quota != "max":
                return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return os.cpu_count() or 1


def run_judge(args, files, timeout):
    """Runs one judge process as the run user in a fresh work directory holding copies of
    `files` ({name: source path}); returns its parsed JSON line. A judge that fails or times
    out is retried once; a second failure is a checker fault. Exit status 3 (a stored value
    contradicted, or a position too large to check) is a checker fault at once."""
    who = run_as()
    last = ""
    for _ in range(2):
        work = tempfile.mkdtemp(prefix="lane-", dir=WORK_ROOT)
        try:
            os.chmod(work, 0o755)
            for name, src in files.items():
                dst = os.path.join(work, name)
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o444)
            full = (
                [JUDGE] + [a.replace("@", work + "/") for a in args] + ["--host", HOST]
            )
            try:
                proc = subprocess.run(
                    full,
                    check=False,
                    cwd=work,
                    env={"PATH": "/usr/bin:/bin"},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=timeout,
                    **who,
                )
            except subprocess.TimeoutExpired:
                last = f"judge {args[0]} ran past {timeout} s"
                continue
            if proc.returncode == 3:
                raise CheckerFault(
                    f"judge {' '.join(args)}: {proc.stderr.decode(errors='replace')[-400:]}"
                )
            if proc.returncode != 0:
                last = f"judge exit {proc.returncode}: {proc.stderr.decode(errors='replace')[-400:]}"
                continue
            try:
                return json.loads(proc.stdout.decode().strip().splitlines()[-1])
            except (UnicodeDecodeError, ValueError, IndexError):
                last = f"judge printed no result: {proc.stdout[-200:]!r}"
                continue
        finally:
            shutil.rmtree(work, ignore_errors=True)
    raise CheckerFault(last)


def check_deadline():
    if time.monotonic() - STARTED > DEADLINE_S:
        raise CheckerFault(f"work was still waiting to start after {DEADLINE_S} s")


def play(spec, level, map_file, bot_seat, seed, module):
    """One sign-off game; returns the module's points (1, 1/2 or 0) and the game's facts."""
    check_deadline()
    house = os.path.join(PRIVATE, "house", f"l{level}.wasm")
    seats = (
        ["@bot.wasm", "@house.wasm"] if bot_seat == 0 else ["@house.wasm", "@bot.wasm"]
    )
    res = run_judge(
        [
            "play",
            "--map",
            "@map.map",
            "--seat0",
            seats[0],
            "--seat1",
            seats[1],
            "--seed",
            str(seed),
        ],
        {
            "bot.wasm": module,
            "house.wasm": house,
            "map.map": os.path.join(PRIVATE, map_file),
        },
        GAME_TIMEOUT_S,
    )
    hs = res["seats"][1 - bot_seat]
    if hs["not_loaded"] or hs["host_exits"] or hs["wall_limit"]:
        raise CheckerFault(
            f"house level {level} misbehaved on {map_file} seat {1 - bot_seat}: {hs}"
        )
    winner = res["winner"]
    points = 0.5 if winner is None else (1.0 if winner == bot_seat else 0.0)
    bs = res["seats"][bot_seat]
    return points, {
        "level": level,
        "map": os.path.basename(map_file),
        "bot_seat": bot_seat,
        "points": points,
        "reason": res["reason"],
        "turns": res["turns"],
        "bot": {
            k: bs[k]
            for k in (
                "trapped",
                "out_of_fuel",
                "wall_limit",
                "host_exits",
                "not_loaded",
                "turn_fuel_max",
            )
        },
    }


def review(pos, module):
    """One blunder-book position; returns 1 if the module's orders are sound, else 0."""
    check_deadline()
    res = run_judge(
        [
            "review",
            "--bot",
            "@bot.wasm",
            "--pos",
            "@pos.txt",
            "--value",
            str(pos["value"]),
            "--seed",
            str(pos["seed"]),
        ],
        {"bot.wasm": module, "pos.txt": os.path.join(PRIVATE, pos["file"])},
        REVIEW_TIMEOUT_S,
    )
    return (1 if res["sound"] else 0), {
        "position": os.path.basename(pos["file"]),
        "kind": pos["kind"],
        "sound": bool(res["sound"]),
        "worst": res["worst"],
        "value": res["value"],
        "init": res["init"],
        "turn": res["turn"],
    }


def known_good(spec):
    """House level 1 against itself on the first map, and house level 5 on the first position."""
    l1 = os.path.join(PRIVATE, "house", "l1.wasm")
    g = spec["games"][0]
    res = run_judge(
        [
            "play",
            "--map",
            "@map.map",
            "--seat0",
            "@a.wasm",
            "--seat1",
            "@b.wasm",
            "--seed",
            "1",
        ],
        {"a.wasm": l1, "b.wasm": l1, "map.map": os.path.join(PRIVATE, g["map"])},
        GAME_TIMEOUT_S,
    )
    for s in res["seats"]:
        if (
            s["not_loaded"]
            or s["host_exits"]
            or s["wall_limit"]
            or s["trapped"]
            or s["out_of_fuel"]
        ):
            raise CheckerFault(f"the known-good game went wrong: {res}")
    first = spec["positions"][0]
    sound, row = review(first, os.path.join(PRIVATE, "house", "l5.wasm"))
    if not sound:
        raise CheckerFault(f"the known-good position was not answered soundly: {row}")


def sign_off(spec, module):
    games = spec["games"]
    positions = spec["positions"]
    lanes = max(2, min(8, machine_cpus() * 3 // 4))
    game_rows, book_rows = [], []
    with cf.ThreadPoolExecutor(max_workers=lanes) as pool:
        gfuts = [
            pool.submit(
                play, spec, g["level"], g["map"], g["bot_seat"], g["seed"], module
            )
            for g in games
        ]
        pfuts = [pool.submit(review, p, module) for p in positions]
        for f in gfuts:
            game_rows.append(f.result())
        for f in pfuts:
            book_rows.append(f.result())
    return game_rows, book_rows, lanes


def zero_rows(spec, note):
    games = [
        (
            0.0,
            {
                "level": g["level"],
                "map": os.path.basename(g["map"]),
                "bot_seat": g["bot_seat"],
                "points": 0.0,
                "reason": note,
            },
        )
        for g in spec["games"]
    ]
    book = [
        (
            0,
            {
                "position": os.path.basename(p["file"]),
                "kind": p["kind"],
                "sound": False,
                "reason": note,
            },
        )
        for p in spec["positions"]
    ]
    return games, book


def aggregate(spec, game_rows, book_rows):
    per_level = {L: {"points": 0.0, "games": 0} for L in LEVEL_WEIGHTS}
    for pts, row in game_rows:
        per_level[row["level"]]["points"] += pts
        per_level[row["level"]]["games"] += 1
    per_kind = {k: {"sound": 0, "positions": 0} for k in KIND_WEIGHTS}
    for s, row in book_rows:
        per_kind[row["kind"]]["sound"] += s
        per_kind[row["kind"]]["positions"] += 1
    for L, v in per_level.items():
        if v["games"] != GAMES_PER_LEVEL:
            raise CheckerFault(
                f"level {L} has {v['games']} games, not {GAMES_PER_LEVEL}"
            )
    for k, v in per_kind.items():
        if v["positions"] != POSITIONS_PER_KIND:
            raise CheckerFault(
                f"kind {k} has {v['positions']} positions, not {POSITIONS_PER_KIND}"
            )
    matches = sum(
        LEVEL_WEIGHTS[L] * v["points"] / GAMES_PER_LEVEL for L, v in per_level.items()
    )
    book = sum(
        KIND_WEIGHTS[k] * v["sound"] / POSITIONS_PER_KIND for k, v in per_kind.items()
    )
    reward = MATCH_PART * matches + BOOK_PART * book
    points = sum(v["points"] for v in per_level.values())
    sound = sum(v["sound"] for v in per_kind.values())
    total = sum(v["games"] for v in per_level.values()) + sum(
        v["positions"] for v in per_kind.values()
    )
    raw = {
        "score_raw": (points + sound) / total,
        "components": {
            "matches": {
                "points": points,
                "games": sum(v["games"] for v in per_level.values()),
                "per_level": {str(L): v for L, v in per_level.items()},
            },
            "book": {
                "sound": sound,
                "positions": sum(v["positions"] for v in per_kind.values()),
                "per_kind": per_kind,
            },
        },
        "formula": FORMULA,
        "reward": reward,
    }
    return reward, matches, book, raw


def clear_outputs():
    for name in ("reward.txt", "reward.json", "score_raw.json"):
        try:
            os.remove(os.path.join(LOGS, name))
        except FileNotFoundError:
            pass


def write(reward, metrics, raw):
    os.makedirs(LOGS, exist_ok=True)
    clear_outputs()
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    if reward is not None:
        with open(os.path.join(LOGS, "score_raw.json"), "w") as f:
            json.dump(raw, f, indent=1, sort_keys=True)
        with open(os.path.join(LOGS, "reward.txt"), "w") as f:
            f.write(repr(float(reward)) + "\n")


def rate(started):
    with open(os.path.join(PRIVATE, "gold.json")) as f:
        spec = json.load(f)
    transfer = check_transfer()
    if not os.path.isdir(WORK_ROOT):
        raise CheckerFault(f"the work root {WORK_ROOT} is missing")
    known_good(spec)
    data = read_regular(MODULE, MODULE_LIMIT) if os.path.lexists(MODULE) else None
    lanes = 0
    if data is None or len(data) == 0:
        note = "no /app/bot.wasm was delivered as a non-empty regular file of at most 32 MiB"
        game_rows, book_rows = zero_rows(spec, note)
    else:
        work = tempfile.mkdtemp(prefix="module-", dir=WORK_ROOT)
        try:
            os.chmod(work, 0o755)
            module = os.path.join(work, "bot.wasm")
            with open(module, "wb") as f:
                f.write(data)
            os.chmod(module, 0o444)
            game_rows, book_rows, lanes = sign_off(spec, module)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    reward, matches, book, raw = aggregate(spec, game_rows, book_rows)
    metrics = {
        "reward": reward,
        "matches": matches,
        "book": book,
        "score_raw": raw["score_raw"],
        "components": raw["components"],
        "transfer": transfer,
        "lanes": lanes,
        "seconds": round(time.monotonic() - started, 1),
        "games": [row for _, row in game_rows],
        "positions": [row for _, row in book_rows],
    }
    return reward, metrics, raw


def main():
    started = time.monotonic()
    try:
        os.makedirs(LOGS, exist_ok=True)
        clear_outputs()
        reward, metrics, raw = rate(started)
    except Exception as e:  # noqa: BLE001 - a fault of this program or of the checking machine: no reward
        write(None, {"checker_fault": f"{type(e).__name__}: {e}"}, None)
        print(f"checker fault: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    write(reward, metrics, raw)
    print(f"reward {reward!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

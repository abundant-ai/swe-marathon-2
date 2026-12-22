"""Signs off the delivered AI module, /app/bot.wasm, as /app/docs/SIGNOFF.md describes.

1. The module that arrived is compared with the receipt the collect step wrote on the working
   machine (size and SHA-256). A missing receipt or a mismatch is a fault of the transfer, not
   of the module.
2. The five house AI modules are checked against the SHA-256 digests in gold.json, then every
   module is compiled once (`seat-host --compile`, as the run user): the delivered module within
   COMPILE_LIMIT_S (BOT_INTERFACE.md section 5), and the house AIs. A delivered module that does
   not compile, lacks an export or is not compiled in time scores 0 on every game and position.
   Every game and position then loads the compiled files.
3. A known-good run: house level 1 plays itself on the first sign-off map, and house level 5
   answers the known-good blunder-book position named in gold.json. If either goes wrong, the
   checking machine is at fault and no reward is published.
4. Sign-off matches: the module plays each of the five house AIs on each sign-off map once from
   each seat, each game with its fixed seed, each in its own judge process (`judge play`). Only a
   destroyed Hearth wins: a win counts 1; a draw (the map's last turn reached, or both Hearths
   destroyed in one turn) and a loss count 0. A game in which the house AI misbehaves (it does
   not load, or its calls reach a wall-time limit) is played once more from the start; if that
   happens again, no reward is published.
5. The blunder book: each position is a review turn at its horizon (1 or 3) in its own judge
   process (`judge review`), which plays the turn and checks by exact search whether the orders
   that stand guarantee the position's stored value against every reply over the horizon. Sound
   orders count 1.
6. reward = 0.9 * sum_L w_L * wins_L / GAMES_PER_LEVEL + 0.1 * sound / POSITIONS, with the level
   weights w = LEVEL_WEIGHTS. Denominators are fixed: a game or position the module loses for
   any reason of its own counts 0.

Every game and position runs as the unprivileged user `vfrun`, in its own process group, from a
fresh work directory holding the map or position, with the compiled modules read-only beside
it. What the module cannot bring about publishes no reward, only metrics.json with the reason:
a judge that fails or does not finish twice (a seat host that exits, hangs or answers out of
protocol, on either seat, makes the judge fail), a seat host that cannot load a compiled module,
a house AI that misbehaves twice, a position whose stored value a reply contradicts, the
transfer, a house module that differs from its digest, and the hard stop reached with work
left. Time: a game is bounded by the seats' wall budgets (BOT_INTERFACE.md section 2) and the
house AIs' fixed fuel, so the games at the lane count fit well inside the hard stop; each
judge's own timeout is cut to the time left before it.

Outputs in /logs/verifier: reward.txt, metrics.json and score_raw.json (the plain fraction of
games won and positions answered soundly, with the counts behind it and the reward formula).
"""

import concurrent.futures as cf
import errno
import hashlib
import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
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

LEVEL_WEIGHTS = {1: 0.02, 2: 0.06, 3: 0.24, 4: 0.30, 5: 0.38}
MATCH_PART = 0.9
BOOK_PART = 0.1
GAMES_PER_LEVEL = 60
POSITIONS = 40
HORIZONS = (1, 3)
FORMULA = {
    "name": "veinfront-signoff",
    "version": 4,
    "reward": "0.9 * sum_L w_L * wins_L / 60 + 0.1 * sound / 40",
    "level_weights": {str(k): v for k, v in LEVEL_WEIGHTS.items()},
    "game_points": {"win": 1, "draw": 0, "loss": 0},
}
# A game takes at most the module seat's wall budget (60 s), the house seat's own calls (a fixed
# fuel per turn, well under 20 s for a whole game on any working machine), the call limit's
# overshoot and a few seat-host starts; 600 s is far beyond that.
GAME_TIMEOUT_S = 600
# A review turn: two calls of at most 10 s each, then the reply check, which the book's positions
# bound to a few seconds for any reply (the judge's step limit).
REVIEW_TIMEOUT_S = 300
# Compiling the delivered module once (stated in BOT_INTERFACE.md section 5).
COMPILE_LIMIT_S = 60
HOUSE_COMPILE_TIMEOUT_S = 300
COMPILED_LIMIT = 1 << 30
# The verifier's timeout_sec is 6,000 s. No judge runs past this point: each one's timeout is cut
# to the time left before it, and a judge that cannot be given RUN_FLOOR_S is not started. Work
# left at the hard stop means the machine is too slow to finish: no reward is published.
HARD_STOP_S = 5600
RUN_FLOOR_S = 30
STARTED = time.monotonic()
# Raised by the first fault: work not yet started is dropped, running judges are ended.
STOP = threading.Event()
LIVE = set()
LIVE_LOCK = threading.Lock()
# What open() reports for something at the module's path that is not a regular file.
NOT_A_FILE = {errno.ELOOP, errno.EISDIR, errno.ENXIO, errno.ENOTDIR, errno.ENODEV}


class CheckerFault(Exception):
    """A fault of the checking machine or of this program: no reward is published."""


def read_regular(path, limit):
    """The bytes of a regular file (never through a link); None if nothing is there, if it is not
    a regular file (a link, a directory, a pipe, a socket, a device), or if it is over `limit`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in NOT_A_FILE:
            return None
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
    """Compares what arrived at MODULE with the collect-time receipt. The collect step always
    writes one, so a missing receipt means the transfer failed."""
    raw = read_regular(RECEIPT, 1 << 20)
    if raw is None:
        raise CheckerFault(
            "no collect receipt arrived, so the transfer cannot be checked"
        )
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
        k: receipt.get(k)
        for k in (
            "moved_aside",
            "user_processes_left",
            "kill_rounds",
            "artifacts_removed",
            "artifacts_left",
        )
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


def time_for(limit):
    """The timeout for one judge or compile: `limit`, cut to the time left before the hard stop."""
    if STOP.is_set():
        raise CheckerFault("stopped after an earlier fault")
    left = HARD_STOP_S - (time.monotonic() - STARTED)
    if left < RUN_FLOOR_S:
        raise CheckerFault(
            f"work was left at the hard stop ({HARD_STOP_S} s): the machine is too slow"
        )
    return min(limit, left)


def run_group(cmd, timeout, cwd):
    """Runs `cmd` as the run user in its own process group; the whole group is killed when the
    timeout passes or a fault stops the sign-off. Returns (status or None on timeout, stdout,
    stderr)."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        **run_as(),
    )
    with LIVE_LOCK:
        LIVE.add(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        kill_group(proc)
        out, err = proc.communicate()
        return None, out, err
    finally:
        kill_group(proc)
        with LIVE_LOCK:
            LIVE.discard(proc)


def kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def stop_everything():
    """After a fault: drop the work not yet started and end every running judge."""
    STOP.set()
    with LIVE_LOCK:
        live = list(LIVE)
    for proc in live:
        kill_group(proc)


def end_run_user():
    """Ends every process of the run user, whatever group it is in: SIGKILL by kill(-1) from a
    child running as that user, until none is left."""
    try:
        pw = pwd.getpwnam(RUN_USER)
    except KeyError:
        return
    if pw.pw_uid == 0 or os.geteuid() != 0:
        return
    for _ in range(20):
        pid = os.fork()
        if pid == 0:
            try:
                os.setgroups([])
                os.setgid(pw.pw_gid)
                os.setuid(pw.pw_uid)
                os.kill(-1, signal.SIGKILL)
            finally:
                os._exit(0)
        os.waitpid(pid, 0)
        if not run_user_left(pw.pw_uid):
            return
        time.sleep(0.05)


def run_user_left(uid):
    """Whether a process of `uid` is still alive (zombies aside)."""
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open(f"/proc/{p}/status") as f:
                fields = dict(line.split(":", 1) for line in f if ":" in line)
        except OSError:
            continue
        if fields.get("State", "").strip()[:1] in ("Z", "X"):
            continue
        if fields.get("Uid", "").split()[:1] == [str(uid)]:
            return True
    return False


def run_judge(args, files, timeout):
    """Runs one judge process as the run user in a fresh work directory holding copies of
    `files` ({name: source path}); returns its parsed JSON line. A judge that fails or does not
    finish is retried once; a second failure is a checker fault. Exit status 3 (a stored value
    contradicted, or a position too large to check) is a checker fault at once."""
    last = ""
    for _ in range(2):
        limit = time_for(timeout)
        work = tempfile.mkdtemp(prefix="lane-", dir=WORK_ROOT)
        try:
            os.chmod(work, 0o755)
            for name, src in files.items():
                dst = os.path.join(work, name)
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o444)
            full = (
                [JUDGE]
                + [a.replace("@", work + "/") for a in args]
                + ["--host", HOST, "--precompiled"]
            )
            code, out, err = run_group(full, limit, work)
            if STOP.is_set():
                raise CheckerFault("stopped after an earlier fault")
            if code is None:
                last = f"judge {args[0]} did not finish within {limit:.0f} s"
                continue
            if code == 3:
                raise CheckerFault(
                    f"judge {' '.join(args)}: {err.decode(errors='replace')[-400:]}"
                )
            if code != 0:
                last = f"judge exit {code}: {err.decode(errors='replace')[-400:]}"
                continue
            try:
                return json.loads(out.decode().strip().splitlines()[-1])
            except (UnicodeDecodeError, ValueError, IndexError):
                last = f"judge printed no result: {out[-200:]!r}"
                continue
        finally:
            shutil.rmtree(work, ignore_errors=True)
    raise CheckerFault(last)


def compile_module(src, dest_dir, name, limit):
    """Compiles `src` once with `seat-host --compile`, as the run user; the result goes to
    dest_dir/name, owned by root and read-only. Returns its path, or None when the module does
    not compile, lacks an export, or is not compiled within `limit` (twice). Any other failure
    of the compiler, twice, is a checker fault."""
    who = pwd.getpwnam(RUN_USER) if os.geteuid() == 0 else None
    last = ""
    timed_out = False
    for _ in range(2):
        tmp = tempfile.mkdtemp(prefix="compile-", dir=WORK_ROOT)
        try:
            if who:
                os.chown(tmp, who.pw_uid, who.pw_gid)
            os.chmod(tmp, 0o700)
            out = os.path.join(tmp, "module.cwasm")
            code, _, err = run_group(
                [HOST, "--compile", out, src], time_for(limit), WORK_ROOT
            )
            if STOP.is_set():
                raise CheckerFault("stopped after an earlier fault")
            if code == 0:
                data = read_regular(out, COMPILED_LIMIT)
                if not data:
                    raise CheckerFault(
                        f"the compiler wrote no compiled module for {src}"
                    )
                dest = os.path.join(dest_dir, name)
                with open(dest, "xb") as f:
                    f.write(data)
                os.chmod(dest, 0o444)
                return dest
            if code == 1:
                return None
            last = (
                f"not compiled within {limit} s"
                if code is None
                else f"compiler exit {code}: {err.decode(errors='replace')[-300:]}"
            )
            timed_out = code is None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if timed_out:
        return None
    raise CheckerFault(f"compiling {os.path.basename(src)}: {last}")


def house_trouble(seat):
    """What, if anything, went wrong with a house AI's seat: on a working machine a house AI
    always loads and its calls stay far inside the wall-time limits. (A seat host that exits,
    hangs or breaks the protocol makes the judge itself fail.)"""
    bad = [k for k in ("not_loaded", "wall_limit", "over_budget") if seat.get(k)]
    return ", ".join(bad)


def outcome(winner, bot_seat):
    if winner is None:
        return "draw"
    return "win" if winner == bot_seat else "loss"


def play(spec, level, map_file, bot_seat, seed, compiled):
    """One sign-off game; returns the module's points (1 for a win, else 0) and the game's
    facts."""
    seats = [compiled["bot"], compiled[level]]
    if bot_seat == 1:
        seats.reverse()
    for attempt in (1, 2):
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
            {"map.map": os.path.join(PRIVATE, map_file)},
            GAME_TIMEOUT_S,
        )
        hs = res["seats"][1 - bot_seat]
        trouble = house_trouble(hs)
        if not trouble:
            break
        if attempt == 2:
            raise CheckerFault(
                f"house level {level} misbehaved twice on {map_file} seat {1 - bot_seat}: {trouble}"
            )
    result = outcome(res["winner"], bot_seat)
    points = 1.0 if result == "win" else 0.0
    bs = res["seats"][bot_seat]
    return points, {
        "level": level,
        "map": os.path.basename(map_file),
        "bot_seat": bot_seat,
        "result": result,
        "points": points,
        "reason": res["reason"],
        "turns": res["turns"],
        "replayed": attempt == 2,
        "bot": {
            k: bs[k]
            for k in (
                "trapped",
                "out_of_fuel",
                "wall_limit",
                "over_budget",
                "not_loaded",
                "turn_fuel_max",
                "wall_ms",
            )
        },
    }


def review(pos, module):
    """One blunder-book position; returns 1 if the module's orders are sound at the position's
    horizon, else 0."""
    res = run_judge(
        [
            "review",
            "--bot",
            module,
            "--pos",
            "@pos.txt",
            "--value",
            str(pos["value"]),
            "--seed",
            str(pos["seed"]),
        ],
        {"pos.txt": os.path.join(PRIVATE, pos["file"])},
        REVIEW_TIMEOUT_S,
    )
    if res.get("horizon") != pos["horizon"] or res.get("value") != pos["value"]:
        raise CheckerFault(f"the judge read {pos['file']} differently: {res}")
    return (1 if res["sound"] is True else 0), {
        "position": os.path.basename(pos["file"]),
        "kind": pos["kind"],
        "horizon": pos["horizon"],
        "sound": res["sound"] is True,
        "value": res["value"],
        "init": res["init"],
        "turn": res["turn"],
        "steps": res.get("steps"),
    }


def known_good(spec, compiled):
    """House level 1 against itself on the first map, and house level 5 on the known-good
    position."""
    g = spec["games"][0]
    res = run_judge(
        [
            "play",
            "--map",
            "@map.map",
            "--seat0",
            compiled[1],
            "--seat1",
            compiled[1],
            "--seed",
            "1",
        ],
        {"map.map": os.path.join(PRIVATE, g["map"])},
        GAME_TIMEOUT_S,
    )
    for s in res["seats"]:
        if house_trouble(s) or s["trapped"] or s["out_of_fuel"]:
            raise CheckerFault(f"the known-good game went wrong: {res}")
    first = next(
        p for p in spec["positions"] if p["file"] == spec["known_good_position"]
    )
    sound, row = review(first, compiled[5])
    if not sound:
        raise CheckerFault(f"the known-good position was not answered soundly: {row}")


def sign_off(spec, compiled):
    games = spec["games"]
    positions = spec["positions"]
    lanes = max(2, min(8, machine_cpus() * 3 // 4))
    pool = cf.ThreadPoolExecutor(max_workers=lanes)
    try:
        gfuts = [
            pool.submit(
                play, spec, g["level"], g["map"], g["bot_seat"], g["seed"], compiled
            )
            for g in games
        ]
        pfuts = [pool.submit(review, p, compiled["bot"]) for p in positions]
        for f in cf.as_completed(gfuts + pfuts):
            f.result()
        game_rows = [f.result() for f in gfuts]
        book_rows = [f.result() for f in pfuts]
    except BaseException:
        stop_everything()
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        pool.shutdown(wait=True)
    return game_rows, book_rows, lanes


def zero_rows(spec, note):
    games = [
        (
            0.0,
            {
                "level": g["level"],
                "map": os.path.basename(g["map"]),
                "bot_seat": g["bot_seat"],
                "result": "loss",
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
                "horizon": p["horizon"],
                "sound": False,
                "reason": note,
            },
        )
        for p in spec["positions"]
    ]
    return games, book


def aggregate(spec, game_rows, book_rows):
    per_level = {
        L: {"wins": 0, "draws": 0, "losses": 0, "games": 0} for L in LEVEL_WEIGHTS
    }
    for _, row in game_rows:
        v = per_level[row["level"]]
        v[{"win": "wins", "draw": "draws", "loss": "losses"}[row["result"]]] += 1
        v["games"] += 1
    per_horizon = {h: {"sound": 0, "positions": 0} for h in HORIZONS}
    per_kind = {}
    for s, row in book_rows:
        per_horizon[row["horizon"]]["sound"] += s
        per_horizon[row["horizon"]]["positions"] += 1
        k = per_kind.setdefault(row["kind"], {"sound": 0, "positions": 0})
        k["sound"] += s
        k["positions"] += 1
    for L, v in per_level.items():
        if v["games"] != GAMES_PER_LEVEL:
            raise CheckerFault(
                f"level {L} has {v['games']} games, not {GAMES_PER_LEVEL}"
            )
    positions = sum(v["positions"] for v in per_horizon.values())
    if positions != POSITIONS:
        raise CheckerFault(f"the book has {positions} positions, not {POSITIONS}")
    matches = sum(
        LEVEL_WEIGHTS[L] * v["wins"] / GAMES_PER_LEVEL for L, v in per_level.items()
    )
    sound = sum(v["sound"] for v in per_horizon.values())
    book = sound / POSITIONS
    reward = MATCH_PART * matches + BOOK_PART * book
    wins = sum(v["wins"] for v in per_level.values())
    games = sum(v["games"] for v in per_level.values())
    raw = {
        "score_raw": (wins + sound) / (games + positions),
        "components": {
            "matches": {
                "wins": wins,
                "draws": sum(v["draws"] for v in per_level.values()),
                "losses": sum(v["losses"] for v in per_level.values()),
                "games": games,
                "per_level": {str(L): v for L, v in per_level.items()},
            },
            "book": {
                "sound": sound,
                "positions": positions,
                "per_horizon": {str(h): v for h, v in per_horizon.items()},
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
    data = read_regular(MODULE, MODULE_LIMIT)
    lanes = 0
    compile_s = None
    work = tempfile.mkdtemp(prefix="modules-", dir=WORK_ROOT)
    try:
        os.chmod(work, 0o755)
        compiled = {}
        for level in LEVEL_WEIGHTS:
            src = os.path.join(work, f"l{level}.wasm")
            shutil.copyfile(os.path.join(PRIVATE, "house", f"l{level}.wasm"), src)
            os.chmod(src, 0o444)
            with open(src, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            if digest != spec["house_sha256"][str(level)]:
                raise CheckerFault(f"house level {level} differs from its digest")
            path = compile_module(src, work, f"l{level}.cwasm", HOUSE_COMPILE_TIMEOUT_S)
            if path is None:
                raise CheckerFault(f"house level {level} does not compile")
            compiled[level] = path
        known_good(spec, compiled)
        if not data:
            note = "no /app/bot.wasm was delivered as a non-empty regular file of at most 32 MiB"
            game_rows, book_rows = zero_rows(spec, note)
        else:
            module = os.path.join(work, "bot.wasm")
            with open(module, "xb") as f:
                f.write(data)
            os.chmod(module, 0o444)
            t0 = time.monotonic()
            compiled["bot"] = compile_module(module, work, "bot.cwasm", COMPILE_LIMIT_S)
            compile_s = round(time.monotonic() - t0, 2)
            if compiled["bot"] is None:
                note = (
                    "the module does not compile, lacks a required export, or was not "
                    f"compiled within {COMPILE_LIMIT_S} s"
                )
                game_rows, book_rows = zero_rows(spec, note)
            else:
                game_rows, book_rows, lanes = sign_off(spec, compiled)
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
        "compile_seconds": compile_s,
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
        stop_everything()
        end_run_user()
        write(None, {"checker_fault": f"{type(e).__name__}: {e}"}, None)
        print(f"checker fault: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    end_run_user()
    write(reward, metrics, raw)
    print(f"reward {reward!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

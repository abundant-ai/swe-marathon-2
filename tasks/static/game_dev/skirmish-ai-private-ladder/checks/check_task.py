"""Static checks of the task tree, run before every packaging:

- instruction.md is plain ASCII under 100,000 bytes, and states no time budget;
- nothing the agent can see (instruction.md and environment/) uses the words of a test or
  grading setting, or names the hidden parts' internals;
- the verifier's copies of the engine, the game runner, the sandbox and the unpacker match the
  originals in environment/;
- task.toml has the fields and settings the platform and the team require;
- every crate the images build has a lock file;
- the agent's documents state no weights and no counts of games or positions, and say that a
  draw counts nothing; the weights task.toml states are the signing program's;
- the review examples and designer maps are as many as the documents say, every example has a
  value and every map has at least four routes between the Hearths that share no cell;
- the limits the documents state are the ones the signing program, the game runner and the task
  settings use;
- no cache directory or compiled Python file sits in the tree.

Usage: python3 -I checks/check_task.py
"""

import ast
import re
import sys
import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
BANNED = [
    r"\bbenchmark",
    r"\beval\b",
    r"\bevaluat",
    r"\bgrad(e|ed|er|ing)\b",
    r"\btest harness",
    r"\bhidden\b",
    r"\bverifier\b",
    r"\bscore",
    r"\bladder\b",
    r"\boracle\b",
    r"\bharbor\b",
    r"\boddish\b",
    r"\breward\b",
    r"\bplaytest",
    r"\bunit test",
    r"\btold apart\b",
    r"\bindistinguishable\b",
]
TIME_WORDS = [r"\b\d+\s*(hours?|days?|minutes?)\b", r"\btime budget\b"]
TEXT_SUFFIXES = {".md", ".rs", ".c", ".toml", ".sh", ".txt", ".map", ".py", ""}


def agent_visible():
    yield TASK / "instruction.md"
    for p in sorted((TASK / "environment").rglob("*")):
        if p.is_file() and "target" not in p.parts and p.suffix in TEXT_SUFFIXES:
            yield p


def main():
    problems = []
    ins = (TASK / "instruction.md").read_bytes()
    if len(ins) >= 100_000:
        problems.append(f"instruction.md is {len(ins)} bytes")
    try:
        ins.decode("ascii")
    except UnicodeDecodeError as e:
        problems.append(f"instruction.md is not ASCII: {e}")
    for pat in TIME_WORDS:
        if re.search(pat, ins.decode(errors="replace"), flags=re.IGNORECASE):
            problems.append(f"instruction.md mentions a time: {pat}")
    for p in agent_visible():
        text = p.read_text(errors="replace")
        for pat in BANNED:
            for m in re.finditer(pat, text, flags=re.IGNORECASE):
                line = text[: m.start()].count("\n") + 1
                problems.append(f"{p.relative_to(TASK)}:{line}: {m.group(0)!r}")
        if any(ord(ch) > 126 or (ord(ch) < 32 and ch not in "\n\t") for ch in text):
            problems.append(
                f"{p.relative_to(TASK)} has characters outside printable ASCII"
            )
    pairs = [
        ("environment/app/engine", "tests/runner/engine"),
        ("environment/app/arena", "tests/runner/arena"),
        ("environment/app/host/seat_host.c", "tests/runner/host/seat_host.c"),
        ("environment/build/unpack.py", "tests/runner/unpack.py"),
    ]
    for a, b in pairs:
        pa, pb = TASK / a, TASK / b
        fa = (
            {
                p.relative_to(pa): p.read_bytes()
                for p in pa.rglob("*")
                if p.is_file() and "target" not in p.parts
            }
            if pa.is_dir()
            else {Path("."): pa.read_bytes()}
        )
        fb = (
            {
                p.relative_to(pb): p.read_bytes()
                for p in pb.rglob("*")
                if p.is_file() and "target" not in p.parts
            }
            if pb.is_dir()
            else {Path("."): pb.read_bytes()}
        )
        if fa != fb:
            problems.append(f"{b} differs from {a}: run scripts/sync_runner.py")
    cfg = tomllib.loads((TASK / "task.toml").read_text())
    if cfg.get("artifacts") != ["/app/bot.wasm", "/var/lib/veinfront/receipt.json"]:
        problems.append("task.toml artifacts")
    if cfg["verifier"].get("environment_mode") != "separate":
        problems.append("task.toml verifier mode")
    if cfg["verifier"]["environment"].get("network_mode") != "no-network":
        problems.append("task.toml verifier network")
    if cfg["agent"].get("timeout_sec") != 34560:
        problems.append("task.toml agent timeout")
    for key in (
        "difficulty_explanation",
        "solution_explanation",
        "verification_explanation",
        "open_internet_justification",
    ):
        if not cfg["metadata"].get(key):
            problems.append(f"task.toml metadata.{key} missing")
    for crate in (
        "environment/app/arena",
        "environment/app/bot",
        "environment/app/sparring/a",
        "environment/app/sparring/b",
        "tests/runner/judge",
    ):
        if not (TASK / crate / "Cargo.lock").is_file():
            problems.append(f"{crate} has no Cargo.lock")
    problems += stated_numbers(cfg)
    for p in problems:
        print("FAIL", p)
    print(f"{len(problems)} problems")
    return 1 if problems else 0


def constants(path, names):
    """Top-level constant assignments of a Python file, without running it."""
    tree = ast.parse(path.read_text())
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            t = node.targets[0]
            if isinstance(t, ast.Name) and t.id in names:
                found[t.id] = ast.literal_eval(node.value)
    return found


def stated_numbers(cfg):
    problems = []
    v = constants(
        TASK / "tests" / "verify.py",
        {
            "LEVEL_WEIGHTS",
            "MATCH_PART",
            "BOOK_PART",
            "GAMES_PER_LEVEL",
            "POSITIONS",
            "COMPILE_LIMIT_S",
            "HARD_STOP_S",
        },
    )
    if (
        abs(sum(v["LEVEL_WEIGHTS"].values()) - 1) > 1e-9
        or abs(v["MATCH_PART"] + v["BOOK_PART"] - 1) > 1e-9
    ):
        problems.append("verify.py weights do not sum to 1")
    verify_text = (TASK / "tests" / "verify.py").read_text()
    if '"game_points": {"win": 1, "draw": 0, "loss": 0}' not in verify_text:
        problems.append("verify.py game points are not win 1, draw 0, loss 0")
    weights = ", ".join(f"{w:.2f}" for _, w in sorted(v["LEVEL_WEIGHTS"].items()))
    if weights not in cfg["metadata"]["verification_explanation"]:
        problems.append(f"task.toml does not state the level weights {weights}")
    docs = {
        p.name: p.read_text() for p in (TASK / "environment/app/docs").glob("*.md")
    } | {"instruction.md": (TASK / "instruction.md").read_text()}
    for name, text in docs.items():
        for pat in (
            r"\b0\.\d\d\b",
            r"\b\d+ (sign-off )?(games|positions|maps)\b",
            r"\b(300|340)\b",
        ):
            for m in re.finditer(pat, text):
                problems.append(f"{name} states a weight or a count: {m.group(0)!r}")
    if "A draw counts nothing" not in docs["SIGNOFF.md"]:
        problems.append("SIGNOFF.md does not say that a draw counts nothing")
    examples = sorted((TASK / "environment/app/review-examples").glob("*.txt"))
    horizons = [
        int(re.search(r"^review (\d+)$", e.read_text(), flags=re.MULTILINE).group(1))
        for e in examples
    ]
    if (len(examples), horizons.count(1), horizons.count(3)) != (16, 12, 4):
        problems.append(f"review examples: {len(examples)} with horizons {horizons}")
    for e in examples:
        if not re.search(r"^value -?\d+$", e.read_text(), flags=re.MULTILINE):
            problems.append(f"{e.name} has no value line")
    maps = sorted((TASK / "environment/app/maps").glob("*.map"))
    if len(maps) != 12:
        problems.append(f"{len(maps)} designer maps, the documents say twelve")
    for m in maps:
        if disjoint_routes(m.read_text()) < 4:
            problems.append(f"{m.name} has fewer than four disjoint routes")
    if sum(1 for m in maps if "rule " in m.read_text()) < 2:
        problems.append("fewer than two designer maps set rule settings")
    iface = (TASK / "environment/app/docs/BOT_INTERFACE.md").read_text()
    arena = (TASK / "environment/app/arena/src/lib.rs").read_text()
    for name, words in (
        ("WALL_LIMIT", "10 seconds"),
        ("GAME_WALL", "60 seconds"),
        ("READY_LIMIT", "60 seconds"),
    ):
        m = re.search(
            rf"pub const {name}: Duration = Duration::from_secs\((\d+)\);", arena
        )
        if (
            not m
            or f"**{m.group(1)} seconds**" not in iface
            and f"{m.group(1)} seconds" not in iface
        ):
            problems.append(f"arena {name} is not stated in BOT_INTERFACE.md")
        if m and f"{m.group(1)} seconds" != words:
            problems.append(
                f"arena {name} is {m.group(1)} s, the documents say {words}"
            )
    if f"**{v['COMPILE_LIMIT_S']} seconds**" not in iface:
        problems.append(
            "verify.py COMPILE_LIMIT_S is not the compile limit BOT_INTERFACE.md states"
        )
    if v["HARD_STOP_S"] >= cfg["verifier"]["timeout_sec"] - 300:
        problems.append(
            "verify.py HARD_STOP_S leaves under 300 s of the verifier timeout"
        )
    for path in (
        p
        for top in ("environment", "tests", "solution")
        for p in (TASK / top).rglob("*")
    ):
        if (
            path.name in {"__pycache__", ".pytest_cache", ".ruff_cache"}
            or path.suffix == ".pyc"
        ):
            problems.append(f"{path.relative_to(TASK)} is a cache")
    return problems


def disjoint_routes(text):
    """Routes between the two Hearths of a map text that share no cell (Hearth cells aside):
    unit-capacity max flow over split cells."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    radius = int(lines[0].split()[1])
    cells, hearth = {}, {}
    for i, r in enumerate(range(-radius, radius + 1)):
        chars = [c for c in lines[1 + i] if not c.isspace()]
        qs = [q for q in range(-radius, radius + 1) if abs(q + r) <= radius]
        for ch, q in zip(chars, qs):
            cells[(q, r)] = ch != "#"
            if ch in "Hh":
                hearth[ch] = (q, r)
    a, b = hearth["H"], hearth["h"]
    nodes = [c for c, ok in cells.items() if ok]
    cap = {}

    def add(u, w):
        cap[(u, w)] = cap.get((u, w), 0) + 1
        cap.setdefault((w, u), 0)

    for c in nodes:
        if c not in (a, b):
            add((c, 0), (c, 1))
        out = (c, 0) if c in (a, b) else (c, 1)
        for dq, dr in ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)):
            t = (c[0] + dq, c[1] + dr)
            if cells.get(t):
                add(out, (t, 0))
    adj = {}
    for u, w in cap:
        adj.setdefault(u, []).append(w)
    src, dst = (a, 0), (b, 0)
    flow = 0
    while True:
        prev = {src: None}
        queue = [src]
        for u in queue:
            for w in adj.get(u, []):
                if w not in prev and cap[(u, w)] > 0:
                    prev[w] = u
                    queue.append(w)
        if dst not in prev:
            return flow
        w = dst
        while prev[w] is not None:
            u = prev[w]
            cap[(u, w)] -= 1
            cap[(w, u)] += 1
            w = u
        flow += 1


if __name__ == "__main__":
    sys.exit(main())

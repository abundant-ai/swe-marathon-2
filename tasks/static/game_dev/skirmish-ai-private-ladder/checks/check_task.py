"""Static checks of the task tree, run before every packaging:

- instruction.md is plain ASCII under 100,000 bytes, and states no time budget;
- nothing the agent can see (instruction.md and environment/) uses the words of a test or
  grading setting, or names the hidden parts' internals;
- the verifier's copies of the engine, the game runner, the sandbox and the unpacker match the
  originals in environment/;
- task.toml has the fields and settings the platform and the team require;
- every crate the images build has a lock file;
- the weights and limits the documents state are the ones the signing program, the game runner
  and the task settings use.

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
            "KIND_WEIGHTS",
            "MATCH_PART",
            "BOOK_PART",
            "COMPILE_LIMIT_S",
            "HARD_STOP_S",
        },
    )
    signoff = (TASK / "environment/app/docs/SIGNOFF.md").read_text()
    row = re.search(r"^ *\| Parts \|(.+)\|$", signoff, flags=re.MULTILINE)
    parts = [float(x) for x in row.group(1).split("|")] if row else []
    want = [round(90 * v["LEVEL_WEIGHTS"][k], 6) for k in sorted(v["LEVEL_WEIGHTS"])]
    if [round(x, 6) for x in parts] != want:
        problems.append(f"SIGNOFF.md level parts {parts} differ from verify.py {want}")
    formula = " + ".join(f"{w:.2f} S{k}" for k, w in sorted(v["LEVEL_WEIGHTS"].items()))
    if formula not in signoff:
        problems.append(f"SIGNOFF.md does not state the matches as {formula!r}")
    if (
        v["MATCH_PART"] != 0.9
        or v["BOOK_PART"] != 0.1
        or v["KIND_WEIGHTS"] != {"combat": 0.5, "economy": 0.5}
    ):
        problems.append(
            "verify.py parts differ from SIGNOFF.md (90 matches, 10 book, 5 + 5)"
        )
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
    return problems


if __name__ == "__main__":
    sys.exit(main())

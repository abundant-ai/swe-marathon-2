"""Static checks of the task tree, run before every packaging:

- instruction.md is plain ASCII under 100,000 bytes, and states no time budget;
- nothing the agent can see (instruction.md and environment/) uses the words of a test or
  grading setting, or names the hidden parts' internals;
- the verifier's copies of the engine, the game runner, the sandbox and the unpacker match the
  originals in environment/;
- task.toml has the fields and settings the platform and the team require;
- every crate the images build has a lock file.

Usage: python3 -I checks/check_task.py
"""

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
    for p in problems:
        print("FAIL", p)
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

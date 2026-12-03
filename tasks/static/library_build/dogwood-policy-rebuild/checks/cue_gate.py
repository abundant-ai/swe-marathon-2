"""The cue gate: no audit-visible task file names the platform, the grading, sibling tasks or the QA.

Usage: python3 -I cue_gate.py

Two checks, each failing on any hit:
- the words: a case-insensitive pattern over `task.toml`, `instruction.md`, both Dockerfiles, the
  working machine's hooks (`environment/fsmaint/*`) and the grading side (`tests/test.sh`,
  `tests/*.py`, `tests/verifier/*.py`);
- the names: no path the task installs on the working machine (the hooks' folder and files, the
  state folder, the artifacts in `task.toml`), no hook command and no process the hooks start
  holds `uplink`, `deliver`, `cap`, `grade` or `verify`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
WORDS = re.compile(
    r"\b(QA|harbor|oddish|sympy|carve|goose|basedpl|harfbuzz|back ?office|weave|stockwell|"
    r"benchmark|evaluation platform|grading (image|machine|run)|the grader|task\.toml|"
    r"D-[MS]\d+|R2-[MS]\d+|fix round|pass \d+|precap|delivery|hand-?off|uplink)\b",
    re.IGNORECASE,
)
NAMES = ("uplink", "deliver", "cap", "grade", "verify")


def files() -> list[Path]:
    out = [
        TASK / "task.toml",
        TASK / "instruction.md",
        TASK / "environment" / "HANDOVER.md",
        TASK / "environment" / "Dockerfile",
        TASK / "tests" / "Dockerfile",
        TASK / "tests" / "test.sh",
    ]
    out += sorted(
        p for p in (TASK / "environment" / "fsmaint").iterdir() if p.is_file()
    )
    out += sorted((TASK / "tests").glob("*.py"))
    out += sorted((TASK / "tests" / "verifier").glob("*.py"))
    return out


def installed_names() -> list[str]:
    """The task's own paths and process names on the working machine."""
    names = [
        p.name for p in (TASK / "environment" / "fsmaint").iterdir() if p.is_file()
    ]
    text = (TASK / "environment" / "Dockerfile").read_text()
    names += re.findall(r"(/usr/local/lib/[\w.-]+|/var/lib/[\w.-]+)", text)
    toml = (TASK / "task.toml").read_text()
    names += re.findall(r'"(/[^"]+)"', toml.split("[task]")[0])
    names += re.findall(r'command = "([^"]+)"', toml)
    return names


def main() -> int:
    hits: list[str] = []
    for path in files():
        for n, line in enumerate(path.read_text().splitlines(), 1):
            for m in WORDS.finditer(line):
                hits.append(
                    f"{path.relative_to(TASK)}:{n}: {m.group(0)!r}: {line.strip()[:120]}"
                )
    for name in installed_names():
        for part in re.split(r"[/ ]", name):
            low = part.lower()
            for word in NAMES:
                if word in low:
                    hits.append(f"name {name!r}: {word!r} in {part!r}")
    for h in hits:
        print(h)
    print(f"{len(hits)} hit(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())

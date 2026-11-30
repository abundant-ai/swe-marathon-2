"""Copy the shared sources in common/ to the places the images and the oracle read them from.

usage: python3 -I scripts/sync_common.py [--check]

common/stream.py     -> tests/stream.py, environment/resources/stream.py
common/hidden_op.py  -> tests/hidden_op.py
                        solution/op.py (the same file plus a thin subclass whose step()
                        returns only {layer: replaced units}, the interface the task asks for)

With --check nothing is written; the exit status is 1 when any copy is stale.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ORACLE_SUFFIX = """

# --- reference solution: the original operator behind the requested interface ---
_LabOperator = Operator


class Operator(_LabOperator):
    def step(self):
        event = super().step()
        if event is None:
            return None
        return {i: list(units) for i, units in event["resets"].items()}
"""


def targets() -> dict[Path, str]:
    stream = (ROOT / "common/stream.py").read_text()
    hidden = (ROOT / "common/hidden_op.py").read_text()
    oracle = hidden.replace(
        '"""The lab\'s lost operator',
        '"""Reference solution. The lab\'s lost operator',
        1,
    )
    return {
        ROOT / "tests/stream.py": stream,
        ROOT / "environment/resources/stream.py": stream,
        ROOT / "tests/hidden_op.py": hidden,
        ROOT / "solution/op.py": oracle.rstrip("\n") + "\n" + ORACLE_SUFFIX,
    }


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for path, text in targets().items():
        if not path.is_file() or path.read_text() != text:
            stale.append(path.relative_to(ROOT))
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
    for p in stale:
        print(("stale: " if check else "wrote: ") + str(p))
    return 1 if (check and stale) else 0


if __name__ == "__main__":
    sys.exit(main())

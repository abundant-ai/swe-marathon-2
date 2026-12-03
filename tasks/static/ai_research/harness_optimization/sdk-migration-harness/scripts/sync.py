"""Copy what the grader image needs from environment/ into tests/, or check the copies.

    python3 scripts/sync.py           # write the copies
    python3 scripts/sync.py --check   # exit 1 if any copy differs from its original

The grader is built from tests/ alone, so it carries its own copy of what the agent sees at /app
(the SDKs, the staging services, the quota and runtime notes), the starter agent, the shared review,
gate and replay code, and the model meter. The two wharfline packages also share their testing
fake, which lives in the 3.0 tree and is copied into 2.x.
"""

from __future__ import annotations

import filecmp
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
ENV = TASK / "environment"
TESTS = TASK / "tests"

TREES = {
    ENV / "sdk": TESTS / "app" / "sdk",
    ENV / "staging": TESTS / "app" / "staging",
    ENV / "agent": TESTS / "starter",
}
FILES = {
    ENV / "QUOTA.md": TESTS / "app" / "QUOTA.md",
    ENV / "quota.json": [TESTS / "app" / "quota.json", TESTS / "quota.json"],
    ENV / "RUNTIME.md": TESTS / "app" / "RUNTIME.md",
    ENV / "worker.lock.json": [
        TESTS / "app" / "worker.lock.json",
        TESTS / "worker.lock.json",
    ],
    ENV / "requirements.txt": TESTS / "requirements.txt",
    ENV / "requirements-2x.txt": TESTS / "requirements-2x.txt",
    ENV / "worker" / "broker.py": TESTS / "verifier" / "broker.py",
    ENV / "staging" / "bin" / "cellrun.py": TESTS / "verifier" / "cellrun.py",
    ENV / "staging" / "bin" / "review.py": TESTS / "verifier" / "review.py",
    ENV / "staging" / "bin" / "gate.py": TESTS / "verifier" / "gate.py",
    ENV / "sdk" / "wharfline-3.0" / "wharfline" / "testing" / "_platform.py": ENV
    / "sdk"
    / "wharfline-2.9"
    / "wharfline"
    / "testing"
    / "_platform.py",
    ENV / "sdk" / "wharfline-3.0" / "wharfline" / "testing" / "__init__.py": ENV
    / "sdk"
    / "wharfline-2.9"
    / "wharfline"
    / "testing"
    / "__init__.py",
    ENV / "sdk" / "wharfline-3.0" / "wharfline" / "_context.py": ENV
    / "sdk"
    / "wharfline-2.9"
    / "wharfline"
    / "_context.py",
}
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def pairs():
    for src, dsts in FILES.items():
        for dst in dsts if isinstance(dsts, list) else [dsts]:
            yield src, dst


def tree_differs(a: Path, b: Path) -> bool:
    if not b.is_dir():
        return True
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__", ".DS_Store"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return True
    return any(tree_differs(a / d, b / d) for d in cmp.common_dirs)


def main(argv: list[str]) -> int:
    check = "--check" in argv
    stale = []
    for src, dst in pairs():
        if not dst.is_file() or not filecmp.cmp(src, dst, shallow=False):
            stale.append(dst)
            if not check:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
    for src, dst in TREES.items():
        if tree_differs(src, dst):
            stale.append(dst)
            if not check:
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst, ignore=IGNORE)
    for path in stale:
        print(("differs: " if check else "copied: ") + str(path.relative_to(TASK)))
    return 1 if check and stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

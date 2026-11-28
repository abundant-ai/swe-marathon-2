"""Apply a named mutant from any of the mutant tables to an extracted source tree, in place.

Usage: python3 -I apply_mutant.py SRC_DIR NAME
Looks NAME up in feature_mutants, equivalence_mutants_A and equivalence_mutants_B (next to this
file); each patch's old text must occur exactly once.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLES = ("feature_mutants.py", "equivalence_mutants_A.py", "equivalence_mutants_B.py")


def table(name: str) -> dict:
    """The MUTANTS dict of one table file, or {} if it is absent."""
    path = HERE / name
    if not path.exists():
        return {}
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MUTANTS


def main() -> int:
    """Patch SRC_DIR with mutant NAME."""
    src, name = Path(sys.argv[1]), sys.argv[2]
    for t in TABLES:
        m = table(t).get(name)
        if m is None:
            continue
        texts = {}
        for rel, old, new in m["patches"]:
            p = src / rel
            text = texts.get(p, p.read_text(encoding="utf-8"))
            if text.count(old) != 1:
                raise SystemExit(
                    f"{name}: patch text found {text.count(old)} times in {rel}"
                )
            texts[p] = text.replace(old, new)
        for p, text in texts.items():
            p.write_text(text, encoding="utf-8")
        print(f"{name} ({t}): {len(m['patches'])} patches applied")
        return 0
    raise SystemExit(f"no mutant named {name}")


if __name__ == "__main__":
    sys.exit(main())

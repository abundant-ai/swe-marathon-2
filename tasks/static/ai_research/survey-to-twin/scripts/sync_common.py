"""Copy the shared sources in common/ to the places the images and the oracle read them from.

usage: python3 -I scripts/sync_common.py [--check]

common/signatures.py                -> tests/signatures.py
common/twin_pkg/__init__.py,
common/twin_pkg/__main__.py         -> solution/twin/, environment/resources/twin/
common/twin_pkg/impl_stub.py        -> environment/resources/twin/_impl.py

common/maker.py (builders only), textbook.py, structure.py, impl_textbook.py,
impl_structure.py                   -> prior_packages(), written only to scratch
                                       space by make_truth.py and checks/

The two baseline twins (textbook and structure) carry the maker's builders, so
they ship nowhere: not in tests/ and not in any image. A leftover
tests/textbook_twin or tests/structure_twin is reported as stray.

The reference solution's own files (solution/solve.sh, solution/infer/,
solution/twin/_maker.py and _impl.py) are written by hand and not synced: its
twin is a template that infer.install fills with measured values, so nothing
of common/maker.py or tests/truth.json reaches it.

Standard library only. With --check nothing is written; the exit status is 1
when any copy is stale. A stray baseline directory gives status 1 either way.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "common" / "twin_pkg"
ADAPTER = "# ---------------------------------------------------------------- adapter"
MAKER_HEAD = '"""The closed maker\'s ranges.'
PRIORS = ("textbook_twin", "structure_twin")


def _builders() -> str:
    """common/maker.py without the renderer adapter (which needs numpy and render.py)."""
    text = (ROOT / "common" / "maker.py").read_text()
    head, sep, _ = text.partition(ADAPTER)
    if not sep or MAKER_HEAD not in head:
        raise SystemExit("common/maker.py changed shape; update sync_common.py")
    return head.rstrip("\n") + "\n"


def targets() -> dict[Path, str]:
    init = (PKG / "__init__.py").read_text()
    main = (PKG / "__main__.py").read_text()
    sol = ROOT / "solution" / "twin"
    stub = ROOT / "environment" / "resources" / "twin"
    return {
        ROOT / "tests" / "signatures.py": (
            ROOT / "common" / "signatures.py"
        ).read_text(),
        sol / "__init__.py": init,
        sol / "__main__.py": main,
        stub / "__init__.py": init,
        stub / "__main__.py": main,
        stub / "_impl.py": (PKG / "impl_stub.py").read_text(),
    }


def prior_packages() -> dict[str, str]:
    """The two baseline twins as {"<name>/twin/<file>": text}.

    They carry the maker's builders (and the structure twin its rule
    switches), so they are never written into the task: make_truth.py and
    checks/ write them to a scratch directory to grade them.
    """
    init = (PKG / "__init__.py").read_text()
    main = (PKG / "__main__.py").read_text()
    builders = _builders()
    textbook = (ROOT / "common" / "textbook.py").read_text()
    if "\nimport maker\n" not in textbook:
        raise SystemExit("common/textbook.py changed shape; update sync_common.py")
    textbook = textbook.replace("\nimport maker\n", "\nfrom . import _maker as maker\n")
    structure = (ROOT / "common" / "structure.py").read_text()
    if "\nimport maker\nimport textbook\n" not in structure:
        raise SystemExit("common/structure.py changed shape; update sync_common.py")
    structure = structure.replace(
        "\nimport maker\nimport textbook\n",
        "\nfrom . import _maker as maker\nfrom . import _textbook as textbook\n",
    )
    tb, st = "textbook_twin/twin/", "structure_twin/twin/"
    return {
        tb + "__init__.py": init,
        tb + "__main__.py": main,
        tb + "_maker.py": builders,
        tb + "_textbook.py": textbook,
        tb + "_impl.py": (PKG / "impl_textbook.py").read_text(),
        st + "__init__.py": init,
        st + "__main__.py": main,
        st + "_maker.py": builders,
        st + "_textbook.py": textbook,
        st + "_structure.py": structure,
        st + "_impl.py": (PKG / "impl_structure.py").read_text(),
    }


def write_priors(dest: Path) -> Path:
    """Write prior_packages() under dest (a scratch directory); return dest."""
    for rel, text in prior_packages().items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return dest


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for path, text in targets().items():
        if not path.is_file() or path.read_text() != text:
            stale.append(path.relative_to(ROOT))
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                if path.suffix == ".sh":
                    path.chmod(0o755)
    for p in stale:
        print(("stale: " if check else "wrote: ") + str(p))
    stray = [n for n in PRIORS if (ROOT / "tests" / n).exists()]
    for n in stray:
        print(f"stray: tests/{n} (baselines are built in scratch space; delete it)")
    return 1 if stray or (check and stale) else 0


if __name__ == "__main__":
    sys.exit(main())

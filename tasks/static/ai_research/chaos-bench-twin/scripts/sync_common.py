"""Copy the shared sources into the places that ship them (author-only).

common/stopdp.py, common/truth.py   -> tests/                  (the grader's bench)
common/stopdp.py, common/truth.py   -> solution/twin.py        (the truth-copied oracle, inlined)
environment/resources/twin.py       -> tests/textbook_twin.py  (the floor of the score)

usage: python scripts/sync_common.py [--check]   (--check: exit 1 when a copy is stale)
"""

import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
PAIRS = [
    (TASK / "common" / "stopdp.py", TASK / "tests" / "stopdp.py"),
    (TASK / "common" / "truth.py", TASK / "tests" / "truth.py"),
    (
        TASK / "environment" / "resources" / "twin.py",
        TASK / "tests" / "textbook_twin.py",
    ),
]

ORACLE_HEAD = '''"""Reference twin: a verbatim copy of the true bench (author oracle, not an inferred solution).

The model code below is common/stopdp.py and the parameter vector is common/truth.py's TRUE, both
copied from the author's ground truth by scripts/sync_common.py. Nothing here was measured from
the footage. Regenerate with `python scripts/sync_common.py`; do not edit by hand.
"""

'''

ORACLE_TAIL = """

P_TRUE = {params}


def predict(q0, w0, T):
    q0 = np.asarray(q0, dtype=float).reshape(-1, 2)
    w0 = np.asarray(w0, dtype=float).reshape(-1, 2)
    out = simulate(q0, w0, P_TRUE, round(T * FPS))
    return (out + np.pi) % (2 * np.pi) - np.pi
"""


def oracle_source() -> str:
    sys.path.insert(0, str(TASK / "common"))
    import truth

    body = (TASK / "common" / "stopdp.py").read_text()
    params = "(" + ", ".join(repr(float(x)) for x in truth.TRUE) + ")"
    return ORACLE_HEAD + body.rstrip() + "\n" + ORACLE_TAIL.format(params=params)


def main() -> int:
    targets = [(src.read_bytes(), dst) for src, dst in PAIRS]
    targets.append((oracle_source().encode(), TASK / "solution" / "twin.py"))
    stale = [
        dst for data, dst in targets if not dst.exists() or dst.read_bytes() != data
    ]
    if "--check" in sys.argv:
        for d in stale:
            print("stale:", d.relative_to(TASK))
        return 1 if stale else 0
    for data, dst in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    print("synced", len(targets), "files")
    return 0


if __name__ == "__main__":
    sys.exit(main())

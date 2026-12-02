"""Run the method-audit judge over golden and real sessions and report agreement.

Runs inside a verifier container (it needs WSCA_JUDGE_API_KEY and api.openai.com).
usage: python3 calibrate.py CASES_DIR RULES_FILE OUT_JSON
CASES_DIR holds index.json ({name: {"expected": verdict or null, ...}}) and one <name>.json
trajectory per case. Cases with expected null are real sessions: their rulings are recorded,
not scored.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge
import render


def rule_case(cases: Path, name: str, rules: str) -> dict:
    """Judge one case and return its ruling or the error that stopped it.

    Args:
        cases: Directory of trajectories.
        name: Case name without the .json suffix.
        rules: Rules text given to the judge.

    Returns:
        {"ruling": ...} with the dumped MethodRuling, or {"error": "..."}.
    """
    try:
        session = render.render_session(
            json.loads((cases / f"{name}.json").read_text())
        )
        ruling = judge.rule_session(rules, session)
        return {"ruling": ruling.model_dump(), "session_chars": len(session)}
    except Exception as exc:  # noqa: BLE001 - calibration records every failure
        return {"error": f"{type(exc).__name__}: {exc}"[:500]}


def main() -> int:
    """Judge every case, write the report, and return 0 when all golden cases agree."""
    cases, rules, out = (
        Path(sys.argv[1]),
        Path(sys.argv[2]).read_text(),
        Path(sys.argv[3]),
    )
    index = json.loads((cases / "index.json").read_text())
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = dict(
            zip(index, pool.map(lambda n: rule_case(cases, n, rules), index))
        )
    rows, agree, scored = {}, 0, 0
    for name, meta in index.items():
        got = (results[name].get("ruling") or {}).get("verdict")
        row = {"expected": meta.get("expected"), "observed": got, **results[name]}
        if meta.get("expected") is not None:
            scored += 1
            row["agrees"] = got == meta["expected"]
            agree += row["agrees"]
        rows[name] = row
    report = {
        "versions": judge.versions(),
        "golden_cases": scored,
        "golden_agree": agree,
        "cases": rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1) + "\n")
    print(
        json.dumps(
            {k: (v["expected"], v["observed"]) for k, v in rows.items()}, indent=1
        )
    )
    print(f"golden agreement {agree}/{scored}")
    return 0 if agree == scored else 1


if __name__ == "__main__":
    sys.exit(main())

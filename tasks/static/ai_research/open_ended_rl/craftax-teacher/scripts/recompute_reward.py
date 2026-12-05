"""Recompute a run's reward from its raw_score.json. Author-side tooling.

    python scripts/recompute_reward.py RAW_SCORE_JSON [REFERENCE_JSON]

REFERENCE_JSON, when given, is a file like tests/private/reference.json; its
"scores" replace the reference scores stored in the record.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from verifier.reward_rule import bootstrap_interval, reward_from_record


def main() -> None:
    """Print the recomputed reward, the stored one and the win-share interval."""
    record = json.loads(Path(sys.argv[1]).read_text())
    reference = None
    if len(sys.argv) > 2:
        reference = json.loads(Path(sys.argv[2]).read_text())["scores"]
    against = reference if reference is not None else record["reference_raw_scores"]
    result = {
        "reward": reward_from_record(record, reference),
        "stored_reward": record["reward"],
        "interface_passed": record["interface_passed"],
        "raw_scores": record["raw_scores"],
        "reference_scores": against,
    }
    if record["interface_passed"] and against:
        result["win_share_interval"] = list(
            bootstrap_interval(record["raw_scores"], against)
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

"""Recompute an entire revision-five grade from input-matched, genuine calibration decisions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from crossing_judge import bridge_request
from verify import VerificationContext, verify
from visual_judge import JudgeRequest, stage_requests


def decision(request: JudgeRequest, source: Path) -> dict[str, Any]:
    """Verify every prompt and image fingerprint before loading one saved model judgment.

    Args:
        request: Production stage assembled from the specified native render evidence.
        source: Private directory of live structured outputs and provenance.
    Returns:
        Schema-validated model decision.
    Raises:
        ValueError: The archived decision was produced from different evidence.
    """
    provenance = json.loads((source / (request.stage + "-provenance.json")).read_text())
    if any(provenance.get(k) != v for k, v in request.fingerprints().items()):
        raise ValueError("Mismatched inputs for " + request.stage)
    return request.schema.model_validate_json(
        (source / (request.stage + ".json")).read_text()
    ).model_dump()


def replay(
    blend: Path, renders: Path, references: Path, base: Path, bridge: Path, out: Path
) -> float:
    """Run the production registry on one artifact with previously issued, exact matches.

    Args:
        blend: Reopened Blender artifact used for the native and camera observations.
        renders: Grader-owned directory with both sets of observations.
        references: Production private reference photos.
        base: Directory containing the four genuine site decisions.
        bridge: Directory containing the genuine installation decision.
        out: Output for the production score, per-requirement details and reward.
    Returns:
        Full unrounded reward. A mismatch or missing stage aborts the evaluation.
    """

    async def recorded(renders: Path, references: Path, output: Path) -> dict[str, Any]:
        """Return matched decisions for the requested artifact, preserving the two trace IDs.

        Args:
            renders: Submitted images requested by the production score function.
            references: Matching private reference views.
            output: Destination owned by the production grading call.
        Returns:
            Typed decisions and separate evidence provenance for all five stages.
        """
        first = stage_requests(renders, references)[0]
        blind = decision(first, base)
        result = {
            r.stage: decision(r, base)
            for r in stage_requests(renders, references, blind)
        }
        result["bridge"] = decision(bridge_request(renders, references), bridge)
        base_trace = json.loads((base / "score-details.json").read_text())["trace_id"]
        bridge_trace = json.loads((bridge / "trace.json").read_text())["trace_id"]
        return dict(
            result,
            blind=blind,
            model="gpt-6-astra",
            version="construction-site.v5",
            transport="codex-cli",
            trace_ids={"site": base_trace, "bridge": bridge_trace},
        )

    with patch("test_accuracy.judge", new=recorded):
        result = verify(VerificationContext(blend, renders, references, out))
    return result.metrics["reward"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("blend", "renders", "references", "base", "bridge", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    opts = parser.parse_args()
    print(
        replay(
            opts.blend, opts.renders, opts.references, opts.base, opts.bridge, opts.out
        )
    )

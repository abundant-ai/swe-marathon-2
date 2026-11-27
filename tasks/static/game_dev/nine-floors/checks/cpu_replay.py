"""Exercise the real isolated replay registry without requiring machine-local GPU weights."""

import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

sys.path[:0] = ["/tests", "/tests/upstream"]
from expedition import state as schema

sys.modules["craftax.craftax.craftax_state"] = schema
from verifier.contracts import VerificationContext
from verifier.session import Session
from verifier.test_accuracy import collect_replays, test_compiled, test_replay

if __name__ == "__main__":
    ctx = VerificationContext(Path("/logs/verifier"))
    with Session(ctx.output) as player:
        observations, shots, scenes = collect_replays(ctx, player)
    checks = [
        test_replay(replace(ctx, observations=observations, requirement=name))
        for name in observations
    ]
    checks.append(test_compiled(ctx))
    print(
        json.dumps(
            {
                "checks": [asdict(c) for c in checks],
                "frame_count": len(shots),
                "scenes": scenes,
            },
            indent=2,
        ),
        flush=True,
    )

"""Make immutable original training records from a private scenario seed."""

import json
import random
from pathlib import Path


def prepare(case: dict, dest: Path) -> None:
    """Create genuine variable-length next-token training documents and disclosed job parameters."""
    dest.mkdir(parents=True, exist_ok=True)
    spec = case["job"]
    (dest / "job.json").write_text(json.dumps(spec) + "\n")
    rng = random.Random(case["corpus_seed"])
    needed = (
        case["end"] + spec["prefetch"] * max(case["old"], case["new"]) + 3
    ) * spec["pack"]
    count = 0
    doc = 0
    with (dest / "corpus.jsonl").open("w") as f:
        while count < needed:
            length = rng.choice(
                [
                    3,
                    7,
                    spec["pack"] // 2 + 3,
                    spec["pack"] + 9,
                    2 * spec["pack"] - 3,
                    4 * spec["pack"] + 1,
                ]
            ) + rng.randrange(5)
            topic = rng.randrange(2, spec["vocab"] - 1)
            tokens = [1, topic]
            for pos in range(length - 2):
                prev = tokens[-1]
                tokens.append(
                    (prev + topic + (doc % 7) * (pos % 9) + rng.randrange(4))
                    % (spec["vocab"] - 2)
                    + 2
                )
            tokens.append(0)
            f.write(json.dumps(tokens, separators=(",", ":")) + "\n")
            count += len(tokens) - 1
            doc += 1

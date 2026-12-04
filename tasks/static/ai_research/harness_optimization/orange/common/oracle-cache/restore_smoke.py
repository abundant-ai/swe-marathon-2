"""Model-free cloud smoke for the production cached-index restore path."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, "/tests")

import chromadb
from verifier.application.client import ApplicationClient
from verifier.config import GenerationConfig, ScoringConfig
from verifier.contracts import HeldOutCase, VerificationContext
from verifier.oracle_cache import OracleCacheConfig, restore_oracle_cache


class NoJudge:
    """Fail if this storage-only smoke unexpectedly attempts model grading."""

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Reject judge execution during the storage smoke.

        Args:
            case: Unexpected private question.
            answer: Unexpected application answer.

        Raises:
            RuntimeError: Always; no model calls are authorized by this smoke.
        """
        raise RuntimeError("Storage smoke must not invoke judges")


def main() -> None:
    """Restore the real corpus and test application access and private isolation.

    Called by the author smoke controller in fresh CPU containers with no external
    egress or model credentials. Writes measured counts and observations to JSON.
    """
    app = ApplicationClient(Path("/app"), uid=10001)
    context = VerificationContext(
        app,
        Path("/tests/private/corpus.json"),
        (),
        NoJudge(),
        Path("/logs/verifier"),
        ScoringConfig(question_concurrency=1),
        GenerationConfig(1, 180, 3),
        3600,
        oracle_cache=OracleCacheConfig(Path("/tests/private/oracle-cache"), 500),
    )
    app.clear_state()
    result = restore_oracle_cache(context)
    client = chromadb.HttpClient(
        host=app.environment["ORANGE_CHROMA_HOST"],
        port=int(app.environment["ORANGE_CHROMA_PORT"]),
    )
    collection = client.get_collection("chunks", embedding_function=None)
    one = collection.get(limit=1, include=["embeddings", "documents"])
    query = collection.query(
        query_embeddings=one["embeddings"], n_results=20, include=["documents"]
    )
    assert one["documents"][0] in query["documents"][0]
    result["vector_search_matches_cached_quote"] = True
    probe = app.run(
        [
            app.python(),
            "-c",
            (
                "import asyncio, main; r=asyncio.run(main.retrieve('release', 'bm25')); "
                "assert r.passages; print(len(r.passages))"
            ),
        ]
    )
    result["oracle_bm25_passages"] = int(probe.stdout.strip())
    private = app.run(
        ["test", "-r", "/tests/private/oracle-cache/manifest.json"],
        require_success=False,
    )
    assert private.code != 0
    result["candidate_cannot_read_snapshot"] = True
    assert "ORANGE_EVAL_ORACLE_CACHE" not in app.environment
    result["candidate_environment_has_no_cache_switch"] = True
    blocked = app.run(
        [
            app.python(),
            "-c",
            "import urllib.request; urllib.request.urlopen('https://example.com', timeout=5)",
        ],
        require_success=False,
        timeout=15,
    )
    assert blocked.code != 0
    result["external_network_blocked"] = True
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    (output / "restore-smoke.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

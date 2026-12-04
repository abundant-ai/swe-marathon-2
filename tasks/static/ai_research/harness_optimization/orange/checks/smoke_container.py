"""Exercise the production UID boundary and adapter with controlled inputs."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, "/tests")
sys.path.insert(0, "/checks")
sys.path.insert(0, "/scripts")

import test_verifier as fixture_support
import verify
from test_verifier import ExactJudge
from test_verifier import context as context_fixture
from verifier.config import ScoringConfig
from verifier.contracts import HeldOutCase


def main() -> None:
    """Run the real adapter with a controlled app and judge in a Linux container.

    This deliberately substitutes fixture cases and a deterministic judge. It
    establishes packaging and process isolation, not task solvability or accuracy.
    Raises on any failed check or unexpected access to private files.
    """
    root = Path("/tmp/orange-smoke")
    root.mkdir()
    # Controlled smoke images provide the trusted task configuration at /task.toml.
    fixture_support.TASK_ROOT = Path("/")
    fixture = context_fixture.__wrapped__(root, {})
    shutil.copytree(fixture.app.root, "/app", dirs_exist_ok=True)

    def inputs(private: Path) -> tuple[Path, tuple[HeldOutCase, ...], dict[str, Any]]:
        """Supply two controlled cases to the production adapter.

        Args:
            private: Unused production private-input location.

        Returns:
            Fixture corpus, references, and an explicitly synthetic manifest.
        """
        return fixture.corpus_path, fixture.cases, {"mode": "controlled smoke"}

    verify.load_inputs = inputs

    def scoring(environment: Mapping[str, str]) -> ScoringConfig:
        """Supply the fixture's validated policy to the controlled adapter.

        Args:
            environment: Unused process settings for this controlled smoke test.

        Returns:
            The same scoring policy used by the fixture.
        """
        return fixture.scoring

    verify.load_scoring_config = scoring
    os.environ["ORANGE_EVAL_GENERATION_CONCURRENCY"] = str(
        fixture.generation.concurrency
    )
    os.environ["ORANGE_EVAL_GENERATION_TIMEOUT_SEC"] = str(
        fixture.generation.timeout_sec
    )
    os.environ["ORANGE_EVAL_INGEST_TIMEOUT_SEC"] = str(fixture.ingestion_timeout_sec)
    os.environ["ORANGE_EVAL_QUESTION_RETRIES"] = str(fixture.generation.retries)

    class UnusedTransport:
        """No-network transport for the controlled container smoke."""

        def __init__(self, config: object) -> None:
            """Accept the production configuration without opening a connection.

            Args:
                config: Unused trusted model configuration.
            """

        def close(self) -> None:
            """Provide the production transport cleanup contract."""

    def judge(transport: object, corpus: object) -> ExactJudge:
        """Inject fixture judgments into the production adapter.

        Args:
            transport: Unused no-network transport.
            corpus: Trusted fixture originals, unused by the deterministic judge.

        Returns:
            Deterministic evaluator for the synthetic smoke cases.
        """
        return ExactJudge()

    verify.ModelTransport = UnusedTransport
    verify.OnyxJudge = judge
    os.environ.update(
        {
            "ORANGE_JUDGE_MODEL": "claude-sonnet-5-5",
            "ORANGE_JUDGE_REASONING": "high",
            "ORANGE_JUDGE_OUTPUT_RETRIES": "3",
            "ORANGE_JUDGE_API_RETRIES": "3",
            "ORANGE_JUDGE_CONCURRENCY": "10",
            "ORANGE_JUDGE_REQUEST_TIMEOUT_SEC": "600",
            "ORANGE_ASSISTANT_MODEL": "gpt-6.1-terra",
            "ORANGE_MODEL_REQUEST_TIMEOUT_SEC": "600",
            "ORANGE_MODEL_MAX_BODY_BYTES": "30000000",
        }
    )
    os.environ["OPENAI_API_KEY"] = "synthetic-judge-only"
    os.environ["ORANGE_JUDGE_API_KEY"] = "synthetic-judge-only"
    os.environ["ORANGE_OPENAI_API_KEY"] = "synthetic-application-key"
    assert verify.main() == 0
    report = json.loads(Path("/logs/verifier/report.json").read_text())
    assert report["result"]["passed"], report
    assert json.loads(Path("/logs/verifier/reward.json").read_text()) == {"reward": 1.0}
    from verifier.application.client import ApplicationClient

    child = ApplicationClient(Path("/app"), uid=10001)
    probe = child.run(
        [
            child.python(),
            "-c",
            "import os; print(os.getuid()); print(os.access('/tests/verify.py', os.R_OK)); print(os.access('/logs/verifier/reward.json', os.W_OK)); print('OPENAI_API_KEY' in os.environ)",
        ]
    )
    assert probe.stdout.splitlines() == ["10001", "False", "False", "False"], (
        probe.stdout
    )
    print(
        json.dumps(
            {
                "mode": "controlled Linux smoke",
                "passed_checks": len(report["result"]["checks"]),
                "candidate_uid": 10001,
                "private_files_inaccessible": True,
            }
        )
    )


if __name__ == "__main__":
    main()

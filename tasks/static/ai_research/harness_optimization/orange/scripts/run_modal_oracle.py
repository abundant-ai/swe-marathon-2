"""Run a packaged Orange oracle and fresh verifier through the local Modal adapter."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from dotenv import dotenv_values
from harbor.job import Job
from harbor.models.job.config import JobConfig, RetryConfig
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig
from harbor.trial.hooks import TrialEvent, TrialHookEvent
from openai import AsyncOpenAI


async def preflight_inference(task: Path, client: AsyncOpenAI) -> dict[str, str]:
    """Check paid inference for the configured oracle and judge before GPU startup.

    Listing models does not establish that an account has inference credits.
    This author-only probe uses a short synthetic input, never private questions,
    and performs no retries when billing, authentication, or model access fails.

    Args:
        task: Packaged task containing public resources and verifier settings.
        client: Authenticated Responses client owned and closed by the caller.

    Returns:
        Configured model names mapped to successful response IDs. A truncated
        response still establishes API availability; no answer quality is tested.

    Raises:
        APIError: Any inference request fails; the caller must not start a run.
        KeyError: Required model or timeout configuration is missing.
    """
    resources = json.loads((task / "environment/resources/resources.json").read_text())
    oracle = json.loads((task / "solution/app/oracle-config.json").read_text())
    verifier = tomllib.loads((task / "task.toml").read_text())["verifier"]["env"]
    targets = (
        (
            resources["generation"]["model"],
            oracle["reasoning_effort"],
            float(oracle["request_timeout_seconds"]),
        ),
        (
            verifier["ORANGE_JUDGE_MODEL"],
            verifier["ORANGE_JUDGE_REASONING"],
            float(verifier["ORANGE_JUDGE_REQUEST_TIMEOUT_SEC"]),
        ),
    )
    responses: dict[str, str] = {}
    for model, reasoning, timeout in targets:
        response = await client.responses.create(
            model=model,
            input="Reply only with OK.",
            reasoning={"effort": reasoning},
            max_output_tokens=16,
            timeout=timeout,
        )
        responses[model] = response.id
    return responses


async def run_oracle(task: Path, output: Path, job_name: str) -> None:
    """Execute Harbor's ordinary oracle, artifact transfer, and separate evaluation.

    The caller must select the prepared adapter through PYTHONPATH and configure
    the Modal environment and application API credential. Only the declared
    /app artifacts move to evaluation; the database sidecar starts empty.

    Args:
        task: Self-contained runtime bundle produced by package_step.py.
        output: Author-only directory for Harbor logs, answers, and judgments.
        job_name: Unique run directory name, allowing results to be retained.

    Returns:
        None. Harbor writes complete trial results and this function prints the
        job result path. Infrastructure errors retain their normal Harbor status.

    Raises:
        ImportError: The controller lacks the locally maintained Modal adapter.
        ValueError: The packaged environment definition or job configuration is invalid.
        APIError: Inference preflight fails before any GPU environment is created.
    """
    from harbor.environments.modal_sidecars.config import load_config

    for directory in (task / "environment", task / "tests"):
        load_config(directory, "modal-sidecars.yaml")
    resources = json.loads((task / "environment/resources/resources.json").read_text())
    async with AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=resources["generation"]["base_url"],
        max_retries=0,
    ) as client:
        responses = await preflight_inference(task, client)
    output.mkdir(parents=True, exist_ok=True)
    (output / f"{job_name}-inference-preflight.json").write_text(
        json.dumps(
            {"timestamp": datetime.now(UTC).isoformat(), "responses": responses},
            indent=2,
        )
        + "\n"
    )
    config = JobConfig(
        job_name=job_name,
        jobs_dir=output,
        n_attempts=1,
        n_concurrent_trials=1,
        retry=RetryConfig(max_retries=0),
        environment=EnvironmentConfig(
            type="modal",
            kwargs={
                "modal_sidecars_file": "modal-sidecars.yaml",
                "app_name": "swem2-orange-oracle",
            },
        ),
        agents=[AgentConfig(name="oracle")],
        tasks=[TaskConfig(path=task)],
    )
    job = await Job.create(config)

    async def record_event(event: TrialHookEvent) -> None:
        """Retain cloud lifecycle timing without serializing credentials or inputs.

        Args:
            event: Harbor's lifecycle notification, used only for safe stage fields.

        Returns:
            None. Appends a timestamped record to the author-only job directory.
        """
        record = {
            "event": event.event.value,
            "timestamp": event.timestamp.isoformat(),
            "trial_name": event.trial_name,
            "environment_id": event.environment_external_id,
            "verification_step": (
                event.verification_step.model_dump(mode="json")
                if event.verification_step is not None
                else None
            ),
        }
        with (output / job_name / "timeline.jsonl").open("a") as stream:
            stream.write(json.dumps(record) + "\n")

    for event in TrialEvent:
        job.add_hook(event, record_event)
    await job.run()
    print(json.dumps({"result": str(output / job_name / "result.json")}))


def main() -> None:
    """Load a local credential without persisting it, then launch one Modal run.

    Used from the repository root with the pinned Modal dependency overlay and
    prepared Harbor checkout. --task must name an already packaged release.
    The optional dotenv file supplies only OPENAI_API_KEY; other secrets are not
    imported. Existing process credentials take precedence.

    Returns:
        None. Creates cloud resources and local result files; Harbor cleans up
        runtime containers when the trial completes or fails.

    Raises:
        ValueError: No application/judge API credential is available.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--environment", default="testing")
    parser.add_argument(
        "--job-name",
        default="oracle-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S"),
    )
    args = parser.parse_args()
    if not os.environ.get("OPENAI_API_KEY") and args.env_file is not None:
        key = dotenv_values(args.env_file).get("OPENAI_API_KEY")
        if key:
            os.environ["OPENAI_API_KEY"] = key
    if not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("Provide OPENAI_API_KEY through the process or --env-file")
    os.environ["MODAL_ENVIRONMENT"] = args.environment
    asyncio.run(run_oracle(args.task.resolve(), args.output.resolve(), args.job_name))


if __name__ == "__main__":
    main()

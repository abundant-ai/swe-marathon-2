"""Run the standard HTTP cache loader in fresh network-isolated Modal containers."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def stage(package: Path, output: Path) -> Path:
    """Stage only runtime dependencies, private cache, and the oracle submission.

    Args:
        package: Prepared Harbor bundle containing verifier-only snapshots.
        output: Ignored smoke artifacts directory; must be new.

    Returns:
        CPU image context; no author scripts or credentials are copied into it.
    """
    context = output / "context"
    context.mkdir(parents=True)
    for source, target in (
        (package / "tests/verifier", context / "verifier"),
        (package / "tests/private", context / "private"),
        (package / "solution", context / "oracle"),
        (package / "tests/chroma-service", context / "chroma-service"),
        (package / "environment/application", context / "application"),
    ):
        shutil.copytree(source, target)
    shutil.copyfile(
        package / "tests/modal-sidecars.yaml", context / "modal-sidecars.yaml"
    )
    shutil.copyfile(
        ROOT / "common/oracle-cache/restore_smoke.py", context / "restore_smoke.py"
    )
    (context / "Dockerfile").write_text("""FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
COPY application/ /opt/application-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/application uv sync --project /opt/application-project --frozen --no-dev --no-cache
RUN useradd --uid 10001 --create-home candidate
COPY oracle/ /opt/oracle/
RUN /opt/application/bin/python /opt/oracle/oracle.py --install-only && rm -rf /opt/oracle
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
COPY restore_smoke.py /opt/restore_smoke.py
RUN chmod 700 /tests && chown -R candidate:candidate /app && chmod +x /app/orange
ENV PATH="/app:/opt/application/bin:${PATH}"
WORKDIR /app
""")
    return context


async def run(package: Path, output: Path) -> None:
    """Build a CPU smoke image, test restore, retain logs, and stop all resources.

    Args:
        package: Current cached runtime package; no new grading run is launched.
        output: New local directory for context, timings, and protected results.

    Raises:
        RuntimeError: The cloud restore or isolation checks fail.
    """
    from harbor.environments.modal import ModalEnvironment
    from harbor.models.task.config import EnvironmentConfig, NetworkMode, NetworkPolicy
    from harbor.models.trial.paths import TrialPaths

    context = stage(package, output)
    paths = TrialPaths(trial_dir=output / "trial")
    paths.mkdir()
    env = ModalEnvironment(
        environment_dir=context,
        environment_name="oracle-restore-smoke",
        session_id="oracle-restore-" + uuid4().hex[:8],
        trial_paths=paths,
        task_env_config=EnvironmentConfig(
            cpus=8,
            memory_mb=65536,
            storage_mb=131072,
            gpus=0,
            workdir="/app",
            build_timeout_sec=3600,
        ),
        network_policy=NetworkPolicy(network_mode=NetworkMode.NO_NETWORK),
        modal_sidecars_file="modal-sidecars.yaml",
        app_name="swem2-orange-cache-smoke",
        sandbox_timeout_secs=7200,
    )
    started = time.time()
    try:
        await env.start(False)
        (output / "runtime.json").write_text(
            json.dumps(
                {
                    "sandbox_id": env._sandbox.object_id,
                    "started_at": started,
                    "ready_at": time.time(),
                    "models_called": False,
                },
                indent=2,
            )
        )
        print("Fresh restore smoke started", flush=True)
        result = await env.exec(
            "mkdir -p /logs/verifier && /opt/application/bin/python -I /opt/restore_smoke.py > /logs/verifier/smoke.log 2>&1",
            user="root",
            timeout_sec=3600,
        )
        if result.return_code != 0:
            raise RuntimeError("Restore smoke failed; inspect retained smoke.log")
    finally:
        try:
            await env.download_dir("/logs/verifier", output / "logs")
        finally:
            await env.stop(delete=True)


def main() -> None:
    """Parse author locations and run one model-free cloud restore smoke."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.package, args.output))


if __name__ == "__main__":
    main()

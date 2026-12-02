"""Configure the same protected runtime in development and fresh containers."""

from __future__ import annotations

import json
import os
import pwd
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path

from orange_broker.model_gateway import ModelGateway
from orange_broker.network import install_roles
from orange_broker.preflight import validate_host
from orange_broker.service import Broker

# The broker is root in both images. It resolves commands from system
# directories only; /app is writable by the application user.
ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def worker_uids(concurrency: int) -> tuple[int, ...]:
    """List every user ID the broker runs workers under.

    Kept in step with install_roles and the broker services: indexing (10002),
    embedding server (10003), preflight (10004), and one generation (20000+)
    and one CLI (30000+) identity per concurrent question.

    Args:
        concurrency: Configured number of concurrent questions.

    Returns:
        The IDs in that order.
    """
    return (
        10002,
        10003,
        10004,
        *range(20000, 20000 + concurrency),
        *range(30000, 30000 + concurrency),
    )


def require_worker_accounts(concurrency: int) -> None:
    """Fail before any worker starts if one of its identities has no account.

    Called by start_broker. Without an /etc/passwd entry, libraries that look up
    the current user (PyTorch picks its cache folder this way) crash inside the
    worker, far from the cause.

    Args:
        concurrency: Configured number of concurrent questions.

    Raises:
        RuntimeError: Names the first user ID with no account.
    """
    for uid in worker_uids(concurrency):
        try:
            pwd.getpwuid(uid)
        except KeyError:
            raise RuntimeError(
                f"Worker user ID {uid} has no account in this image"
            ) from None


def start_broker(environment: Mapping[str, str], *, development: bool) -> Broker:
    """Start the model boundary, embedding service, and protected dispatcher.

    Args:
        environment: Trusted container settings and the platform provider key.
        development: Enable interactive candidate CLI calls in the development image.

    Returns:
        Running broker; the caller must close it and its gateway after use.

    Raises:
        Exception: Invalid policy, missing privileges, or embedding startup failure.
            No submitted handler is launched before this setup succeeds.
    """
    os.environ["PATH"] = ROOT_PATH
    python = Path("/opt/application/bin/python")
    validate_host(python)
    concurrency = int(environment["ORANGE_RUNTIME_CONCURRENCY"])
    require_worker_accounts(concurrency)
    gateway = ModelGateway(
        environment["ORANGE_OPENAI_API_KEY"],
        environment["ORANGE_ASSISTANT_MODEL"],
        float(environment["ORANGE_MODEL_REQUEST_TIMEOUT_SEC"]),
        int(environment["ORANGE_MODEL_MAX_BODY_BYTES"]),
    )
    try:
        chroma = install_roles(
            concurrency,
            gateway.server.server_port,
            environment.get("ORANGE_CHROMA_HOST", "chroma"),
            int(environment.get("ORANGE_CHROMA_PORT", "8000")),
        )
        worker_environment = {
            key: environment[key]
            for key in (
                "LD_LIBRARY_PATH",
                "CUDA_VISIBLE_DEVICES",
                "NVIDIA_VISIBLE_DEVICES",
                "TIKTOKEN_CACHE_DIR",
            )
            if key in environment
        }
        worker_environment.update(
            {
                "PATH": "/opt/application/bin:/opt/runtime/bin:/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin",
                "ORANGE_CHROMA_HOST": chroma,
                "ORANGE_CHROMA_PORT": environment.get("ORANGE_CHROMA_PORT", "8000"),
                "ORANGE_RUNTIME_IMPORT_PATHS": json.dumps(
                    ["/opt/resources", "/opt/application/lib/python3.12/site-packages"]
                ),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
            }
        )
        # The embedding daemon belongs to a separate trusted UID, so workers
        # cannot stop it, modify its scripts, or inherit model-provider secrets.
        subprocess.run(
            [
                str(python),
                "-c",
                "import sys; sys.path.insert(0, '/opt/resources'); from jina import ensure_server; ensure_server()",
            ],
            env=worker_environment,
            user=10003,
            group=10003,
            extra_groups=[],
            cwd="/",
            check=True,
            timeout=180,
        )
        return Broker(
            Path("/app"),
            Path(environment["ORANGE_BROKER_DIRECTORY"]),
            python,
            worker_environment,
            gateway,
            float(environment["ORANGE_RUNTIME_QUESTION_TIMEOUT_SEC"]),
            float(environment["ORANGE_RUNTIME_INGEST_TIMEOUT_SEC"]),
            concurrency,
            development=development,
        )
    except BaseException:
        gateway.close()
        raise


def main() -> int:
    """Keep the development runtime available for independent CLI processes.

    Returns:
        Zero on orderly shutdown. Startup errors terminate the container service.
    """
    broker = start_broker(os.environ, development=True)
    try:
        threading.Event().wait()
    finally:
        broker.close()
        broker.gateway.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

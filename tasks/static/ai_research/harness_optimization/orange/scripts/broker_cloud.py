"""Author-only Modal validation: protected CPU VM, GPU embeddings, private Chroma."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import modal
from task_paths import TASK_ROOT

CHROMA_COMMAND = """
import os,secrets
import uvicorn
from starlette.responses import JSONResponse
from orange_chroma.server import create_app
inner=create_app()
async def application(scope,receive,send):
    if scope['type']=='http':
        headers=dict(scope['headers'])
        expected=('Bearer '+os.environ['SERVICE_TOKEN']).encode()
        if not secrets.compare_digest(headers.get(b'authorization',b''),expected):
            await JSONResponse({'error':'unauthorized'},status_code=401)(scope,receive,send)
            return
    await inner(scope,receive,send)
uvicorn.run(application,host='0.0.0.0',port=8000,log_level='warning')
"""


def wait_service(endpoint: str, token: str) -> None:
    """Wait for authenticated Chroma readiness without logging its token.

    Args:
        endpoint: Fixed controller-owned tunnel URL.
        token: Short-lived service credential.

    Raises:
        TimeoutError: The service does not start within three minutes.
    """
    deadline = time.monotonic() + 180
    with httpx.Client(
        timeout=5, headers={"Authorization": "Bearer " + token}
    ) as client:
        while time.monotonic() < deadline:
            try:
                if client.get(endpoint + "/api/v2/heartbeat").is_success:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
    raise TimeoutError("Chroma service did not become ready")


def create_chroma(app: modal.App) -> tuple[modal.Sandbox, dict[str, str]]:
    """Create an empty, authenticated CPU service with no outbound networking.

    Args:
        app: Authorized Modal testing application.

    Returns:
        Sandbox plus private connection settings; the caller must terminate it.
    """
    directory = TASK_ROOT / "common/chroma-service"
    image = modal.Image.from_dockerfile(
        directory / "Dockerfile", context_dir=directory
    ).entrypoint([])
    token = secrets.token_urlsafe(40)
    sandbox = modal.Sandbox.create(
        "setpriv",
        "--reuid",
        "10002",
        "--regid",
        "10002",
        "--clear-groups",
        "--no-new-privs",
        "--",
        "/opt/chroma-service/.venv/bin/python",
        "-c",
        CHROMA_COMMAND,
        app=app,
        image=image,
        cpu=4,
        memory=16384,
        timeout=14400,
        encrypted_ports=[8000],
        outbound_cidr_allowlist=[],
        env={
            "SERVICE_TOKEN": token,
            "CHROMA_MAX_READ_RECORDS": "100",
            "CHROMA_MAX_BODY_BYTES": "16777216",
            "CHROMA_MAX_QUERY_EMBEDDINGS": "100",
            "CHROMA_HTTP_CONCURRENCY": "256",
            "CHROMA_PERSIST_DIRECTORY": "/var/lib/orange-chroma",
            "ANONYMIZED_TELEMETRY": "False",
        },
    )
    endpoint = sandbox.tunnels()[8000].url
    try:
        wait_service(endpoint, token)
    except BaseException:
        sandbox.terminate()
        raise
    return sandbox, {"endpoint": endpoint, "token": token}


def create_worker(
    app: modal.App, gpu: dict[str, Any], chroma: dict[str, str], output: Path
) -> modal.Sandbox:
    """Build a fresh Linux VM using the task's pinned application dependencies.

    Args:
        app: Authorized Modal application.
        gpu: Credential-free GPU service connection settings.
        chroma: Empty CPU database service settings.
        output: Private local runtime handle destination.

    Returns:
        Running VM. No provider or Codex credential is transferred to the cloud.
    """
    source = Path(gpu["source_environment"])
    image = (
        modal.Image.from_dockerfile(source / "Dockerfile", context_dir=source)
        .entrypoint([])
        .apt_install("iptables", "util-linux")
        .add_local_dir(
            TASK_ROOT / "environment/resources",
            "/opt/resources",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_dir(
            TASK_ROOT / "environment/broker",
            "/opt/broker",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_dir(
            TASK_ROOT / "solution/app",
            "/root/oracle-app",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_dir(
            TASK_ROOT / "experiment/opus-trial100/adapted",
            "/root/opus-app",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_dir(
            TASK_ROOT / "common/broker-validation",
            "/root/broker-validation",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_dir(
            TASK_ROOT / "tests/verifier",
            "/root/private-tests/verifier",
            copy=True,
            ignore=["**/__pycache__/**", "**/*.pyc"],
        )
        .add_local_file(TASK_ROOT / "task.toml", "/root/task.toml", copy=True)
        .run_commands(
            "chmod 700 /root/private-tests /root/broker-validation /root/oracle-app /root/opus-app"
        )
    )
    controller_token = secrets.token_urlsafe(40)
    sandbox = modal.Sandbox.create(
        "sleep",
        "14400",
        app=app,
        image=image,
        runtime="vm",
        cpu=8,
        memory=65536,
        timeout=14400,
        encrypted_ports=[19999],
        env={"AUTHOR_RELAY_TOKEN": controller_token},
        outbound_domain_allowlist=[
            urlsplit(gpu["url"]).hostname,
            urlsplit(chroma["endpoint"]).hostname,
        ],
    )
    config = {
        "embedding": {"endpoint": gpu["url"], "token": gpu["token"]},
        "chroma": chroma,
    }
    try:
        sandbox.filesystem.write_text(json.dumps(config), "/root/services.json")
        output.write_text(
            json.dumps(
                {
                    "sandbox_id": sandbox.object_id,
                    "chroma_endpoint": chroma["endpoint"],
                    "controller_endpoint": sandbox.tunnels()[19999].url,
                    "controller_token": controller_token,
                }
            )
            + "\n"
        )
        output.chmod(0o600)
    except BaseException:
        sandbox.terminate()
        raise
    return sandbox


def main() -> None:
    """Start the author validation topology and retain handles for bounded work."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    arguments.output.mkdir(parents=True, exist_ok=True)
    os.environ["MODAL_ENVIRONMENT"] = "testing"
    gpu = json.loads(
        (TASK_ROOT / "experiment/broker-hardening/gpu-runtime.json").read_text()
    )
    app = modal.App.lookup(
        "orange-runtime-validation", create_if_missing=True, environment_name="testing"
    )
    with modal.enable_output():
        chroma_sandbox, chroma = create_chroma(app)
        try:
            sandbox = create_worker(app, gpu, chroma, arguments.output / "worker.json")
        except BaseException:
            chroma_sandbox.terminate()
            raise
    (arguments.output / "services.json").write_text(
        json.dumps(
            {
                "worker_id": sandbox.object_id,
                "chroma_id": chroma_sandbox.object_id,
                "gpu_id": gpu["sandbox_id"],
                "created_at": time.time(),
                "mode": "author validation, not an Oddish deployment",
            },
            indent=2,
        )
        + "\n"
    )
    print(
        json.dumps({"worker": sandbox.object_id, "chroma": chroma_sandbox.object_id}),
        flush=True,
    )


if __name__ == "__main__":
    main()

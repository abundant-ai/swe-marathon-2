"""Opt-in native Modal GPU, network, and fresh-filesystem smoke test.

Run with HARBOR_RUN_MODAL_SIDECAR_SMOKE=1 and configured Modal credentials.
HARBOR_MODAL_SIDECAR_GPU selects the GPU (default L4). This creates two short-lived
GPU sandboxes sequentially and uses a small HTTP store as the isolated service.
It exercises Harbor's actual adapter, not a standalone Modal script.
"""

import json
import os
import shlex
from pathlib import Path
from uuid import uuid4

import pytest

pytest.importorskip("modal")
from harbor.environments.modal import ModalEnvironment
from harbor.models.task.config import EnvironmentConfig, NetworkMode, NetworkPolicy
from harbor.models.trial.paths import TrialPaths

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("HARBOR_RUN_MODAL_SIDECAR_SMOKE") != "1",
        reason="Set HARBOR_RUN_MODAL_SIDECAR_SMOKE=1 to provision live GPU sandboxes",
    ),
]

SERVICE = """import json, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
database = Path('/private/database.json')
database.parent.mkdir(exist_ok=True)
database.write_text('[]')
class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        'Return the stored records through the public service interface.'
        self.send_response(200)
        self.end_headers()
        if self.path == '/identity':
            no_new_privs = next(line.split()[1] for line in Path('/proc/self/status').read_text().splitlines() if line.startswith('NoNewPrivs:'))
            self.wfile.write(json.dumps({'uid': os.getuid(), 'gid': os.getgid(), 'no_new_privs': no_new_privs}).encode())
        else:
            self.wfile.write(database.read_bytes())
    def do_POST(self) -> None:
        'Replace stored records with the request body for the smoke test.'
        database.write_bytes(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200)
        self.end_headers()
ThreadingHTTPServer(('0.0.0.0', 8000), Handler).serve_forever()
"""


def prepare_environment(root: Path, phase: str) -> ModalEnvironment:
    """Create an authored task using the same native adapter as a trial.

    Args:
        root: Temporary local directory for images and logs.
        phase: Distinguishes development and fresh-verifier resource names.

    Returns:
        Unstarted environment with a GPU main image and a private CPU store.
    """
    directory = root / phase / "environment"
    service = directory / "store"
    service.mkdir(parents=True)
    main_image = os.environ.get(
        "HARBOR_MODAL_SIDECAR_IMAGE", "pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime"
    )
    (directory / "Dockerfile").write_text(
        f"FROM {main_image}\nRUN useradd --uid 10001 --create-home candidate "
        "&& mkdir -p /app && chown candidate:candidate /app\nWORKDIR /app\n"
    )
    (service / "Dockerfile").write_text(
        "FROM python:3.12-slim-bookworm\nCOPY server.py /server.py\n"
        "RUN apt-get update && apt-get install -y --no-install-recommends util-linux "
        "&& rm -rf /var/lib/apt/lists/* && useradd --uid 10002 --no-create-home service "
        "&& mkdir /private && chown service:service /private\nUSER 10002:10002\n"
        'CMD ["python", "/server.py"]\n'
    )
    (service / "server.py").write_text(SERVICE)
    (directory / "modal-sidecars.yaml").write_text(
        json.dumps(
            {
                "main_environment": {"STORE_HOST": "store"},
                "sidecars": {
                    "store": {
                        "build": "store",
                        "user": "10002:10002",
                        "command": ["python", "/server.py"],
                        "allowed_hosts": [],
                        "healthcheck": {
                            "command": [
                                "python",
                                "-c",
                                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000', timeout=2)",
                            ],
                            "timeout_sec": 120.0,
                        },
                    }
                },
            }
        )
    )
    paths = TrialPaths(trial_dir=root / phase / "trial")
    paths.mkdir()
    return ModalEnvironment(
        environment_dir=directory,
        environment_name="native-sidecar-smoke",
        session_id=f"native-{phase}-{uuid4().hex[:12]}",
        trial_paths=paths,
        task_env_config=EnvironmentConfig(
            cpus=2,
            memory_mb=8192,
            gpus=1,
            gpu_types=[os.environ.get("HARBOR_MODAL_SIDECAR_GPU", "L4")],
            workdir="/app",
        ),
        network_policy=NetworkPolicy(
            network_mode=NetworkMode.ALLOWLIST, allowed_hosts=["api.openai.com"]
        ),
        phase_network_policies=[
            NetworkPolicy(
                network_mode=NetworkMode.ALLOWLIST,
                allowed_hosts=["api.openai.com", "example.com"],
            )
        ],
        modal_sidecars_file="modal-sidecars.yaml",
        sandbox_timeout_secs=1200,
        persistent_env={"SMOKE_MAIN_ONLY": "not-a-real-secret"},
    )


async def run_python(
    env: ModalEnvironment, code: str, *, service: str | None = None
) -> str:
    """Execute a bounded probe through Harbor's production command interface.

    Args:
        env: Started test environment.
        code: Python probe to execute.
        service: Optional private CPU service; otherwise run as candidate in main.

    Returns:
        Captured output after asserting the probe succeeded.
    """
    command = "python -c " + shlex.quote(code)
    if service:
        result = await env.service_exec(command, service=service, timeout_sec=40)
    else:
        # su resets PATH; use the image's Python explicitly for the candidate.
        result = await env.exec(
            "/opt/conda/bin/" + command, user="candidate", timeout_sec=40
        )
    assert result.return_code == 0, result
    return (result.stdout or "").strip()


async def test_gpu_isolation_network_and_fresh_evaluation(tmp_path: Path) -> None:
    """Validate inference, private service boundaries, egress, and an empty fresh pair."""
    development = prepare_environment(tmp_path, "development")
    artifact = tmp_path / "app-artifact"
    try:
        await development.start(False)
        print("Native development sandbox started", flush=True)
        assert (
            await run_python(
                development,
                "import torch; assert torch.cuda.is_available(); "
                "x=torch.ones((32,32),device='cuda'); assert (x@x).sum().item()==32768; print('gpu-ok')",
            )
            == "gpu-ok"
        )
        assert (
            await run_python(
                development,
                "from pathlib import Path; import os; "
                "assert not Path('/private/database.json').exists(); "
                "assert not Path('/var/run/docker.sock').exists(); "
                "assert not any(k in os.environ for k in ['MODAL_TOKEN_ID','MODAL_TOKEN_SECRET','ORANGE_JUDGE_API_KEY']); "
                "Path('/app/submission.txt').write_text('submission'); Path('/tmp/development-only').touch(); "
                "print('isolated')",
            )
            == "isolated"
        )
        assert (
            await run_python(
                development,
                "import os, json, urllib.request; "
                "assert 'SMOKE_MAIN_ONLY' not in os.environ; "
                "identity=json.load(urllib.request.urlopen('http://127.0.0.1:8000/identity',timeout=2)); "
                "assert identity == {'uid':10002, 'gid':10002, 'no_new_privs':'1'}, identity; print('separate-env')",
                service="store",
            )
            == "separate-env"
        )
        await run_python(
            development,
            "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://store:8000',data=b'[\"dev-record\"]'),timeout=5)",
        )
        network_probe = """import urllib.request, urllib.error, ssl, socket
try:
    urllib.request.urlopen(_TARGET_URL_, timeout=6, context=ssl._create_unverified_context())
except urllib.error.HTTPError:
    print('connected')
except (urllib.error.URLError, ssl.SSLError, socket.timeout):
    print('blocked')
else:
    print('connected')
"""
        assert (
            await run_python(
                development,
                network_probe.replace(
                    "_TARGET_URL_", repr("https://api.openai.com/v1/models")
                ),
            )
            == "connected"
        )
        # Confirm the exact endpoints are reachable under an expanded policy.
        # Domain allowlists cover TLS only, so use the HTTPS endpoint as the
        # positive control and keep HTTP blocked throughout.
        await development.set_network_policy(
            NetworkPolicy(
                network_mode=NetworkMode.ALLOWLIST,
                allowed_hosts=["api.openai.com", "example.com"],
            )
        )
        assert (
            await run_python(
                development,
                network_probe.replace("_TARGET_URL_", repr("https://example.com")),
            )
            == "connected"
        )
        await development.set_network_policy(
            NetworkPolicy(
                network_mode=NetworkMode.ALLOWLIST,
                allowed_hosts=["api.openai.com"],
            )
        )
        for url in ("http://example.com", "https://example.com"):
            assert (
                await run_python(
                    development, network_probe.replace("_TARGET_URL_", repr(url))
                )
                == "blocked"
            )
        assert (
            await run_python(
                development,
                network_probe.replace(
                    "_TARGET_URL_", repr("https://api.openai.com/v1/models")
                ),
                service="store",
            )
            == "blocked"
        )
        await development.download_dir("/app", artifact)
        print("GPU inference, isolation, and egress probes passed", flush=True)
    finally:
        await development.stop(True)
    evaluation = prepare_environment(tmp_path, "verification")
    try:
        await evaluation.start(False)
        assert (
            await run_python(
                evaluation,
                "import urllib.request; print(urllib.request.urlopen('http://store:8000',timeout=5).read().decode())",
            )
            == "[]"
        )
        await evaluation.upload_dir(artifact, "/app")
        assert (
            await run_python(
                evaluation,
                "from pathlib import Path; assert Path('/app/submission.txt').read_text()=='submission'; "
                "assert not Path('/tmp/development-only').exists(); print('fresh')",
            )
            == "fresh"
        )
        await run_python(
            evaluation,
            "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://store:8000',data=b'[\"private-record\"]'),timeout=5)",
        )
        assert (
            await run_python(
                evaluation,
                "import urllib.request; print(urllib.request.urlopen('http://store:8000',timeout=5).read().decode())",
            )
            == '["private-record"]'
        )
        print(
            "Fresh pair accepted only the application artifact and new service data",
            flush=True,
        )
    finally:
        await evaluation.stop(True)

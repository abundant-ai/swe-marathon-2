"""Harbor entry point: configure trusted inputs and execute the verifier package."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# This process is root. Commands resolve from system directories only, never
# from the submission; this repeats test.sh in case the file is run directly.
os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Harbor invokes this file with Python -I; imports resolve only from /tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, "/opt/resources")
sys.path.insert(0, "/opt/broker")

from orange_broker.service import Broker
from orange_broker.startup import start_broker
from verifier.application.client import ApplicationClient
from verifier.application.model_gateway import ModelGateway
from verifier.config import (
    load_generation_config,
    load_ingestion_timeout,
    load_scoring_config,
)
from verifier.contracts import EvaluationError, VerificationContext
from verifier.corpus import open_corpus
from verifier.inputs import load_inputs
from verifier.onyx.evaluation import OnyxJudge
from verifier.onyx.transport import JudgeConfig, ModelTransport
from verifier.oracle_cache import load_oracle_cache
from verifier.reporting import write_report
from verifier.runner import verify


def main() -> int:
    """Build the isolated production context and map its result to Harbor files.

    Returns:
        Zero for a completed evaluation, including candidate failure; one for an
        invalid run. Candidate CLI and generation processes receive distinct
        unprivileged identities; indexing uses the protected indexing identity.
    """
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.chmod(0o700)
    for name in ("reward.json", "reward.txt"):
        (output / name).unlink(missing_ok=True)
    context: VerificationContext | None = None
    transport: ModelTransport | None = None
    gateway: ModelGateway | None = None
    broker: Broker | None = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "Production verifier must start as root to isolate candidate UID"
            )
        tests = Path(__file__).resolve().parent
        tests.chmod(0o700)
        scoring = load_scoring_config(os.environ)
        generation = load_generation_config(os.environ)
        corpus, cases, manifest = load_inputs(tests / "private")
        (output / "inputs.json").write_text(json.dumps(manifest, indent=2))
        app_root = Path("/app")
        # Harbor sanitizes artifact archives; do not follow links during ownership changes.
        for directory, subdirs, files in os.walk(app_root, followlinks=False):
            os.chown(directory, 0, 0, follow_symlinks=False)
            os.chmod(directory, 0o755, follow_symlinks=False)
            for name in subdirs + files:
                item = Path(directory) / name
                os.chown(item, 0, 0, follow_symlinks=False)
                if item.is_file() and not item.is_symlink():
                    item.chmod((item.stat().st_mode & 0o111) | 0o444)
        environment = {
            "HF_HUB_OFFLINE": "1",
            "TIKTOKEN_CACHE_DIR": os.environ["TIKTOKEN_CACHE_DIR"],
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            **{
                key: os.environ[key]
                for key in (
                    "LD_LIBRARY_PATH",
                    "CUDA_VISIBLE_DEVICES",
                    "NVIDIA_VISIBLE_DEVICES",
                )
                if key in os.environ
            },
        }
        broker = start_broker(os.environ, development=False)
        gateway = broker.gateway
        app = ApplicationClient(
            app_root, uid=10001, environment=environment, broker=broker
        )
        transport = ModelTransport(JudgeConfig.from_environment(os.environ))
        context = VerificationContext(
            app,
            corpus,
            cases,
            OnyxJudge(transport, open_corpus(corpus)),
            output,
            scoring,
            generation,
            load_ingestion_timeout(os.environ),
            oracle_cache=load_oracle_cache(os.environ, tests),
        )
        result = verify(context)
        write_report(output, context, result, None)
        return 0
    except Exception as exc:  # noqa: BLE001 - Handle failures at the task boundary.
        message = (
            str(exc)
            if isinstance(exc, EvaluationError)
            else f"Verifier error: {type(exc).__name__}"
        )
        write_report(output, context, None, message)
        return 1
    finally:
        if transport is not None:
            transport.close()
        if broker is not None:
            broker.close()
        if gateway is not None:
            gateway.close()


if __name__ == "__main__":
    raise SystemExit(main())

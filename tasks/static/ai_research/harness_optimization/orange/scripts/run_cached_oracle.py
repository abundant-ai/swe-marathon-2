"""Build versioned oracle-only snapshots, restore fresh containers, and grade 450 QAs."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import os
import shlex
import shutil
import time
import tomllib
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import dotenv_values
from openai import AsyncOpenAI
from run_modal_oracle import preflight_inference

ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    """Hash a file in bounded memory for cache integrity.

    Args:
        path: Existing corpus, index archive, or indexing source.

    Returns:
        SHA-256 hex digest of the complete file.
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cache_identity(task: Path) -> dict[str, Any]:
    """Fingerprint corpus and indexing dependencies independently of judge prompts.

    Args:
        task: Validated packaged task with the corrected private corpus.

    Returns:
        Stable identity used to reject stale or mismatched index pairs.
    """
    config = json.loads((task / "solution/app/oracle-config.json").read_text())
    paths = [
        "tests/private/corpus.json",
        "environment/uv.lock",
        "environment/application/uv.lock",
        "environment/resources/jina.py",
        "environment/resources/orange_runtime/__init__.py",
        "solution/app/main.py",
        "solution/app/cli.py",
        "environment/resources/prepare_model.py",
    ]
    paths += [
        "solution/app/orange_core/" + name + ".py"
        for name in ("storage", "corpus", "retrieval", "config")
    ]
    paths += [
        str(p.relative_to(task))
        for p in sorted((task / "tests/chroma-service").rglob("*"))
        if p.is_file()
    ]
    values = {name: digest(task / name) for name in paths}
    payload = {
        "format": 2,
        "files": values,
        "chunking": {
            k: config[k]
            for k in ("chunk_tokens", "chunk_overlap_tokens", "tokenizer_encoding")
        },
    }
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return {
        "key": key,
        "corpus_sha256": values["tests/private/corpus.json"],
        "inputs": payload,
    }


def validate_cache(cache: Path, identity: dict[str, Any]) -> dict[str, Any]:
    """Reject incomplete, corrupted, or stale cache artifacts before image building.

    Args:
        cache: Directory containing the paired archives and final manifest.
        identity: Expected source fingerprint computed from the current task.

    Returns:
        Validated manifest; no model calls or container changes occur here.
    """
    manifest = json.loads((cache / "manifest.json").read_text())
    if manifest["identity"] != identity:
        raise ValueError("Cache identity does not match the current indexing inputs")
    for name, expected in manifest["archives"].items():
        if digest(cache / name) != expected:
            raise ValueError("Cache archive integrity failed: " + name)
    if set(manifest["archives"]) != {"state.tar.gz", "chroma.tar.gz"}:
        raise ValueError("Cache must contain both index archives")
    return manifest


def stage_context(
    task: Path, output: Path, identity: dict[str, Any], cache: Path | None
) -> Path:
    """Prepare an oracle-only image context without modifying candidate artifacts.

    Args:
        task: Runtime package with source oracle and the complete private corpus.
        output: New local build-context directory.
        identity: Authenticated cache fingerprint to bake into this image.
        cache: Completed paired snapshots, or None for a fresh ingestion build.

    Returns:
        Standalone verifier-image context used only by this author controller.
    """
    if output.exists():
        shutil.rmtree(output)
    shutil.copytree(task / "tests", output)
    shutil.copytree(task / "solution", output / "oracle")
    shutil.copyfile(ROOT / "common/oracle-cache/driver.py", output / "cache_driver.py")
    (output / "cache-identity.json").write_text(json.dumps(identity, sort_keys=True))
    with (output / "Dockerfile").open("a") as stream:
        stream.write(
            "\nCOPY oracle /opt/oracle\nRUN /opt/application/bin/python /opt/oracle/oracle.py --install-only && rm -rf /opt/oracle\nCOPY cache_driver.py /opt/oracle-cache-driver.py\nCOPY cache-identity.json /opt/cache-identity.json\n"
        )
        if cache is not None:
            validate_cache(cache, identity)
            shutil.copyfile(cache / "state.tar.gz", output / "state.tar.gz")
            stream.write(
                "COPY state.tar.gz /tmp/oracle-state.tar.gz\n"
                "RUN mkdir -p /app/state && tar -xzf /tmp/oracle-state.tar.gz -C /app/state "
                "&& chown -R 10001:10001 /app/state && rm /tmp/oracle-state.tar.gz\n"
            )
    if cache is not None:
        shutil.copyfile(
            cache / "chroma.tar.gz", output / "chroma-service/chroma.tar.gz"
        )
        with (output / "chroma-service/Dockerfile").open("a") as stream:
            stream.write(
                "\nUSER root\nCOPY chroma.tar.gz /tmp/oracle-chroma.tar.gz\n"
                "RUN tar -xzf /tmp/oracle-chroma.tar.gz -C /var/lib/orange-chroma "
                "&& chown -R 10002:10002 /var/lib/orange-chroma "
                "&& rm /tmp/oracle-chroma.tar.gz\nUSER 10002:10002\n"
            )
    else:
        import yaml

        config = yaml.safe_load((output / "modal-sidecars.yaml").read_text())
        command = config["sidecars"]["chroma"]["command"][-1].removeprefix("exec ")
        config["sidecars"]["chroma"]["command"] = [
            "sh",
            "-c",
            command
            + ' & pid=$!; echo "$pid" > /tmp/chroma-server.pid; wait "$pid"; echo stopped > /tmp/chroma-stopped; sleep infinity',
        ]
        (output / "modal-sidecars.yaml").write_text(yaml.safe_dump(config))
    return output


def file_fingerprints(directory: Path) -> dict[str, str]:
    """Hash every staged file to detect edits before reusing an oracle image.

    Args:
        directory: Existing runtime source or complete image build context.

    Returns:
        Relative filenames mapped to SHA-256 digests, without modifying files.
    """
    return {
        str(path.relative_to(directory)): digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def image_source_key(task: Path, identity: dict[str, Any]) -> str:
    """Identify image inputs while allowing runtime-only oracle policy changes.

    Args:
        task: Prepared task supplying verifier and oracle sources.
        identity: Index identity, which already includes chunking policy.

    Returns:
        Fingerprint excluding oracle-config.json: execute_phase uploads that
        authoritative policy on every fresh start. Index changes still invalidate
        the image through the supplied identity.
    """
    files = {
        prefix + "/" + name: value
        for prefix in ("tests", "solution")
        for name, value in file_fingerprints(task / prefix).items()
        if (prefix, name) != ("solution", "app/oracle-config.json")
    }
    payload = {
        "files": files,
        "index": identity["key"],
        "driver": digest(ROOT / "common/oracle-cache/driver.py"),
        "staging": hashlib.sha256(
            inspect.getsource(stage_context).encode()
        ).hexdigest(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def cached_image_context(
    task: Path, output: Path, identity: dict[str, Any], cache: Path
) -> Path:
    """Reuse a verified image context without rebuilding for policy-only changes.

    Args:
        task: Current prepared task; its runtime policy is uploaded separately.
        output: Author run root containing context and integrity metadata.
        identity: Validated index fingerprint.
        cache: Paired archive directory, checked before reuse or staging.

    Returns:
        Context with unchanged bytes for Modal's image cache. Missing or modified
        contexts are regenerated; the metadata stays outside the build context.
    """
    validate_cache(cache, identity)
    context = output / "evaluation-context"
    marker = output / "evaluation-image.json"
    source_key = image_source_key(task, identity)
    if marker.exists() and context.exists():
        previous = json.loads(marker.read_text())
        if previous["source_key"] == source_key and previous[
            "context_files"
        ] == file_fingerprints(context):
            return context
    stage_context(task, context, identity, cache)
    temporary = marker.with_suffix(".pending.json")
    temporary.write_text(
        json.dumps(
            {"source_key": source_key, "context_files": file_fingerprints(context)},
            indent=2,
        )
        + "\n"
    )
    temporary.replace(marker)
    return context


async def execute_phase(
    task: Path, directory: Path, context: Path, mode: str, gpu: str
) -> None:
    """Run one fresh native Modal pair and always collect logs before teardown.

    Args:
        task: Package supplying trusted verifier environment settings.
        directory: Local phase artifacts and final snapshots destination.
        context: Oracle-only Docker build context.
        mode: build for ingestion and snapshotting, evaluate for cached scoring.
        gpu: Explicit GPU selection for this run.

    Returns:
        None. Persists artifacts and resource identities; destroys cloud resources.
    """
    from harbor.environments.modal import ModalEnvironment
    from harbor.models.task.config import EnvironmentConfig, NetworkMode, NetworkPolicy
    from harbor.models.trial.paths import TrialPaths

    directory.mkdir(parents=True, exist_ok=True)
    cfg = tomllib.loads((task / "task.toml").read_text())
    values = dict(cfg["verifier"]["env"])
    for k, v in list(values.items()):
        if v == "${OPENAI_API_KEY}":
            values[k] = os.environ["OPENAI_API_KEY"]
    paths = TrialPaths(trial_dir=directory / "trial")
    paths.mkdir()
    env = ModalEnvironment(
        environment_dir=context,
        environment_name="oracle-cache-" + mode,
        session_id="orange-cache-" + mode + "-" + uuid4().hex[:8],
        trial_paths=paths,
        task_env_config=EnvironmentConfig(
            cpus=8,
            memory_mb=65536,
            storage_mb=131072,
            gpus=1,
            gpu_types=[gpu],
            workdir="/app",
            build_timeout_sec=7200,
        ),
        network_policy=NetworkPolicy(
            network_mode=NetworkMode.ALLOWLIST, allowed_hosts=["api.openai.com"]
        ),
        modal_sidecars_file="modal-sidecars.yaml",
        app_name="swem2-orange-cache",
        sandbox_timeout_secs=21600,
        persistent_env=values,
    )
    started = time.time()
    try:
        await env.start(False)
        oracle_config = task / "solution/app/oracle-config.json"
        await env.upload_file(oracle_config, "/app/oracle-config.json")
        (directory / "runtime.json").write_text(
            json.dumps(
                {
                    "sandbox_id": env._sandbox.object_id,
                    "started_at": started,
                    "ready_at": time.time(),
                    "mode": mode,
                    "oracle_config": json.loads(oracle_config.read_text()),
                },
                indent=2,
            )
        )
        print(
            json.dumps(
                {"phase": mode, "sandbox": env._sandbox.object_id, "ready": True}
            ),
            flush=True,
        )
        command = (
            "mkdir -p /logs/verifier && chmod 700 /logs/verifier && "
            "/opt/verifier/bin/python -I /opt/oracle-cache-driver.py "
            + shlex.quote(mode)
            + " > /logs/verifier/driver-stdout.txt 2>&1"
        )
        result = await env.exec(command, user="root", timeout_sec=18000)
        if result.return_code != 0:
            raise RuntimeError(
                "Oracle " + mode + " failed; see collected driver-stdout.txt"
            )
        if mode == "build":
            stop = await env.service_exec(
                'kill -TERM "$(cat /tmp/chroma-server.pid)"; while [ ! -f /tmp/chroma-stopped ]; do sleep 1; done; tar -czf /tmp/chroma.tar.gz -C /var/lib/orange-chroma .',
                service="chroma",
                timeout_sec=600,
            )
            if stop.return_code != 0:
                raise RuntimeError("Cannot checkpoint Chroma")
            await env.service_download_file(
                "/tmp/chroma.tar.gz", directory / "chroma.tar.gz", service="chroma"
            )
            packed = await env.exec(
                "tar -czf /tmp/state.tar.gz -C /app/state .",
                user="root",
                timeout_sec=600,
            )
            if packed.return_code != 0:
                raise RuntimeError("Cannot checkpoint application state")
            await env.download_file("/tmp/state.tar.gz", directory / "state.tar.gz")
    finally:
        try:
            if env._sandbox is not None:
                await env.download_dir("/logs/verifier", directory / "logs")
        finally:
            await env.stop(True)
    (directory / "phase-timing.json").write_text(
        json.dumps({"started_at": started, "finished_at": time.time()}, indent=2)
    )


async def run(task: Path, output: Path, gpu: str) -> None:
    """Build a cache once, validate it, and evaluate all cases in a new pair.

    Args:
        task: Corrected prepared runtime bundle.
        output: Author artifact root; caches are addressed by input fingerprints.
        gpu: Modal accelerator name.
    """
    resources = json.loads((task / "environment/resources/resources.json").read_text())
    async with AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=resources["generation"]["base_url"],
        max_retries=0,
    ) as client:
        await preflight_inference(task, client)
    identity = cache_identity(task)
    cache = output / "caches" / identity["key"]
    if not (cache / "manifest.json").exists():
        context = stage_context(task, output / "build-context", identity, None)
        await execute_phase(task, cache, context, "build", gpu)
        manifest = {
            "identity": identity,
            "archives": {
                name: digest(cache / name) for name in ("state.tar.gz", "chroma.tar.gz")
            },
        }
        (cache / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    validate_cache(cache, identity)
    context = cached_image_context(task, output, identity, cache)
    run_dir = output / ("evaluation-" + time.strftime("%Y%m%d-%H%M%S"))
    await execute_phase(task, run_dir, context, "evaluate", gpu)
    print(json.dumps({"cache": str(cache), "evaluation": str(run_dir)}), flush=True)


def main() -> None:
    """Load the approved local credential and launch the author-only workflow.

    Returns:
        None. Runs GPU work and paid inference; credentials never enter images.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--gpu", default="A100-80GB")
    args = parser.parse_args()
    os.environ["OPENAI_API_KEY"] = dotenv_values(args.env_file)["OPENAI_API_KEY"]
    os.environ["MODAL_ENVIRONMENT"] = "testing"
    asyncio.run(run(args.task.resolve(), args.output.resolve(), args.gpu))


if __name__ == "__main__":
    main()

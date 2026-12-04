"""Validate and stage private oracle snapshots for a standard Harbor bundle."""

from __future__ import annotations

import hashlib
import json
import runpy
import tempfile
from pathlib import Path
from typing import Any


def digest(path: Path) -> str:
    """Hash an artifact without loading its full contents into memory.

    Args:
        path: Existing runtime file or snapshot archive.

    Returns:
        SHA-256 digest used by packaging and the protected restore manifest.
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cache_package_inputs(
    task: Path, inputs: dict[str, Path], cache: Path, destination: Path
) -> dict[str, Path]:
    """Bind a validated snapshot to the current oracle and private corpus.

    Args:
        task: Author task supplying oracle source and trusted input metadata.
        inputs: Already selected runtime bundle files, including staged services.
        cache: Completed paired Chroma/SQLite snapshot directory.
        destination: Ignored author output directory for generated metadata.

    Returns:
        Additional verifier-only bundle files. No candidate image inputs change.

    Raises:
        ValueError: Snapshot dependencies, chunking, or archive integrity differ.
    """
    manifest: dict[str, Any] = json.loads((cache / "manifest.json").read_text())
    identity = manifest["identity"]
    for name, expected in identity["inputs"]["files"].items():
        if name not in inputs or digest(inputs[name]) != expected:
            raise ValueError("Stale oracle cache dependency: " + name)
    policy = json.loads((task / "solution/app/oracle-config.json").read_text())
    for name, expected in identity["inputs"]["chunking"].items():
        if policy[name] != expected:
            raise ValueError("Stale oracle cache chunking: " + name)
    if set(manifest["archives"]) != {"state.tar.gz", "chroma.tar.gz"}:
        raise ValueError("Expected paired state and Chroma archives")
    for name, expected in manifest["archives"].items():
        if digest(cache / name) != expected:
            raise ValueError("Corrupt oracle cache archive: " + name)
    private = json.loads((task / "tests/private/manifest.json").read_text())
    application = installed_application_hashes(task, inputs)
    metadata = {
        "format": 2,
        "identity": identity,
        "archives": manifest["archives"],
        "application_files": application,
        "documents": private["corpus_records"],
    }
    directory = destination / "cache-metadata" / identity["key"]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "manifest.json"
    path.write_text(json.dumps(metadata, indent=2) + "\n")
    prefix = "tests/private/oracle-cache/"
    return {prefix + "manifest.json": path} | {
        prefix + name: cache / name for name in manifest["archives"]
    }


def installed_application_hashes(task: Path, inputs: dict[str, Path]) -> dict[str, str]:
    """Fingerprint the real installer output, including its interpreter-specific launcher.

    Args:
        task: Trusted author task with the oracle installer.
        inputs: Runtime files selected for the package.

    Returns:
        Expected hashes for application files after normal oracle installation.
        The installer runs in a temporary directory without ingestion or model calls.
    """
    installer = runpy.run_path(str(task / "solution/oracle.py"))
    with tempfile.TemporaryDirectory(prefix="orange-oracle-install-") as temporary:
        app = Path(temporary) / "app"
        context = installer["OracleContext"](
            app, Path("/data/corpus.json"), Path("/opt/application/bin/python")
        )
        installer["install_application"](context)
        return {
            name.removeprefix("solution/app/"): digest(
                app / name.removeprefix("solution/app/")
            )
            for name in inputs
            if name.startswith("solution/app/")
        }

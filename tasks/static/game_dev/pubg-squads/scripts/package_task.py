"""Stage only the game task's runtime files for Oddish."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def add_portable_runtime(bundle: Path, runtime: Path) -> None:
    """Stage the pinned offline dependencies and retain the current public task and rating.

    Args:
        bundle: Private staging directory containing the current task source.
        runtime: Extracted, complete Oddish version 15 source archive.

    Raises:
        ValueError: A runtime file differs from the qualified bundle, or combining the
            environment sections would discard another setting from the current task.
    """
    manifest = (ROOT / "scripts/portable-runtime.sha256").read_text()
    config = bundle / "task.toml"
    current_spec = config.read_text()
    for line in manifest.splitlines():
        expected, name = line.split("  ", 1)
        source = runtime / name
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"Missing portable runtime file: {name}")
        destination = bundle / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        with destination.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Portable runtime checksum mismatch: {name}")
    # Publish each package with its upstream checksum so the source browser can show
    # every installed file, including when it omits very large individual members.
    runtime_dir = bundle / "environment/runtime"
    archive = runtime_dir / "ubuntu-packages.tar"
    packages = runtime_dir / "ubuntu"
    packages.mkdir()
    with tarfile.open(archive, mode="r:") as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            if (
                not member.isfile()
                or name != Path(name).name
                or not (name.endswith(".deb") or name == "deb-sha256.txt")
            ):
                raise ValueError(
                    f"Unexpected offline package archive member: {member.name}"
                )
            payload = tar.extractfile(member)
            if payload is None:
                raise ValueError(f"Cannot read offline package: {name}")
            with payload, (packages / name).open("xb") as output:
                shutil.copyfileobj(payload, output)
    archive.unlink()
    shutil.copy2(
        ROOT / "environment/runtime/install-os.sh", runtime_dir / "install-os.sh"
    )
    # The agent log records what the pinned image and the transferred runtime actually supplied.
    installed_setup = runtime_dir / "agent-setup.sh"
    with installed_setup.open("a") as output:
        output.write(
            "\nsh /app/runtime/agent-inventory.sh || echo 'Public startup inventory incomplete' >&2\n"
        )
    pinned_spec = config.read_text()
    delimiter = "\n[agent]\n"
    current_prefix, current_runtime = current_spec.split(delimiter, 1)
    agent, _ = current_runtime.split("\n[environment]\n", 1)
    setup = "\n[[agent.setup_begin]]\n"
    _, pinned_setup_and_environment = pinned_spec.split(setup, 1)
    merged = current_prefix + delimiter + agent + setup + pinned_setup_and_environment
    expected_config = tomllib.loads(current_spec)
    pinned_config = tomllib.loads(pinned_spec)
    expected_config["agent"] = {**pinned_config["agent"], **expected_config["agent"]}
    for section in ("environment", "verifier"):
        expected_config[section] = pinned_config[section]
    if tomllib.loads(merged) != expected_config:
        raise ValueError("Could not preserve all non-runtime task settings")
    config.write_text(merged)
    # The runtime uses the pinned base and installs from the bundled offline packages.
    # Keep an equivalent, independently buildable recipe without overriding docker_image.
    agent_env = expected_config["environment"]
    (bundle / "environment/Offline.Dockerfile").write_text(
        f"FROM {agent_env['docker_image']}\n"
        "USER root\nWORKDIR /app\n"
        "COPY runtime/ /app/runtime/\nCOPY inputs/ /app/inputs/\n"
        "RUN sh /app/runtime/agent-setup.sh\n"
        + "".join(f"ENV {key}={value}\n" for key, value in agent_env["env"].items())
        + "USER agent\n"
    )
    (bundle / "environment/Offline.Dockerfile.dockerignore").write_text(
        "*\n!runtime/\n!runtime/**\n!inputs/\n!inputs/**\n"
    )
    for relative in (
        "environment/Dockerfile",
        "tests/Dockerfile",
        "tests/.dockerignore",
    ):
        (bundle / relative).unlink(missing_ok=True)


def stage(parent: Path, runtime: Path | None = None) -> Path:
    """Create a new task bundle inside an existing or new destination directory.

    Args:
        parent: Container for release directories. An existing release is never overwritten.
        runtime: Optional extracted reference release for the offline licensed-engine configuration.

    Returns:
        The task-name directory to pass to Oddish preflight or upload.

    Raises:
        FileExistsError: The target bundle already exists.
        ValueError: A selected source is a symlink or the release identity is invalid.
    """
    name = tomllib.loads((ROOT / "task.toml").read_text())["task"]["name"].split("/")[
        -1
    ]
    if not name or name in {".", ".."}:
        raise ValueError("Invalid release identity")
    parent.mkdir(parents=True, exist_ok=True)
    release = parent / name
    if release.exists():
        raise FileExistsError(release)
    selected = [
        ROOT / path for path in ("task.toml", "instruction.md", "environment", "tests")
    ]
    if (ROOT / "solution/solve.sh").is_file():
        selected.append(ROOT / "solution")
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=parent) as tmp:
        bundle = Path(tmp) / name
        for src in selected:
            files = sorted(src.rglob("*")) if src.is_dir() else [src]
            for source in files:
                path = source.relative_to(ROOT)
                if any(
                    part in {"__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache"}
                    for part in path.parts
                ):
                    continue
                if source.is_symlink():
                    raise ValueError(f"Unexpected symlink in release inputs: {path}")
                if not source.is_file() or source.suffix in {".pyc", ".pyo"}:
                    continue
                dest = bundle / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
        if runtime is not None:
            add_portable_runtime(bundle, runtime)
        bundle.rename(release)
    return release


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument(
        "--runtime-from",
        type=Path,
        help="Extracted Oddish v15 task with the pinned offline dependencies",
    )
    args = parser.parse_args()
    print(stage(args.parent, runtime=args.runtime_from))

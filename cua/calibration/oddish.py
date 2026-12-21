"""Read a single-step solver or control trial through the installed Oddish CLI."""

import json
import re
import shutil
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any


def _read(*args: str) -> dict[str, Any]:
    """Read CLI metadata using Oddish's configured organization and credentials."""
    return json.loads(subprocess.check_output(["oddish", *args, "--json"]))


def _download(target: str, pin: list[str], files: dict[str, Path]) -> None:
    """Stream exact file bytes into a fresh collection. Abort on any failed transfer."""

    def fetch(name: str) -> None:
        """Download one pinned file without decoding binary stdout."""
        path = files[name]
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            subprocess.run(
                ["oddish", "cat", target, name, *pin], stdout=output, check=True
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, files))


def _trace(name: str) -> bool:
    """Keep only session evidence and PNGs in the two harness layouts."""
    return (
        bool(
            re.fullmatch(
                r"cua_traces/[^/]+/[^/]+/(?:evidence\.json|(?:shots/)?[^/]+\.png)", name
            )
        )
        and ".." not in Path(name).parts
    )


def unpack(archive: Path, root: Path) -> None:
    """Copy regular evidence files from sessions.tgz without extracting links or metadata."""
    remaining = 2 << 30
    with tarfile.open(archive, "r|gz") as stream:
        for member in stream:
            name = member.name.removeprefix("./")
            if not _trace(name):
                continue
            remaining -= member.size
            if not member.isfile() or remaining < 0:
                raise ValueError(f"Unsafe or oversized evidence: {name}")
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as dest:
                shutil.copyfileobj(stream.extractfile(member), dest)


def collect(
    trial: str, root: Path, source: str, split: str, family: str | None = None
) -> None:
    """Download a pinned task rubric, report and all retained evidence into an empty directory.

    The original solver pool excludes baselines, imports and replaced trials.
    Reference and defect controls must be explicitly identified by the caller.
    Use the same family for all task IDs derived from one application.
    """
    if not re.fullmatch(r"[\w][\w.-]*", trial):
        raise ValueError("Expected an Oddish trial ID")
    info = _read("status", trial)
    if (
        info["id"] != trial
        or info["kind"] != "agent"
        or info["status"] != "success"
        or info.get("superseded_by_trial_id")
        or (info.get("harbor_config") or {}).get("imported_source")
        or not info["task_version_id"]
        or not info["task_version"]
        or not info["attempts"]
    ):
        raise ValueError(
            "Expected a completed original trial with a pinned task version"
        )
    if source == "solver" and re.match(
        r"^(?:agent-)?(?:nop|oracle)(?:-|$)", info["agent"], re.IGNORECASE
    ):
        raise ValueError("Specify --source reference or defect for a control")
    task = info["task_id"]
    version = ["--version", str(info["task_version"])]
    attempt = ["--attempt", str(info["attempts"])]
    src = _read("files", task, *version)
    files = _read("files", trial, *attempt)
    if src["id"] != task or files["id"] != trial or not src.get("source_hash"):
        raise ValueError("Could not pin the task and trial files")
    rubric = {
        entry["path"]
        for entry in src["files"]
        if re.fullmatch(
            r"tests/cua/(?:context\.md|(?:sessions/)?[^/]+\.toml)", entry["path"]
        )
    }
    prefix = "verifier/ux/"
    paths = {f["path"] for f in files["files"]}
    report = "reward-details.json"
    if not rubric or prefix + report not in paths:
        raise ValueError("Expected tests/cua and verifier/ux/reward-details.json")
    _download(task, version, {name: root / name for name in rubric})
    _download(trial, attempt, {prefix + report: root / report})
    archive = root / "sessions.tgz"
    if prefix + archive.name in paths:
        _download(trial, attempt, {prefix + archive.name: archive})
        unpack(archive, root)
        archive.unlink()
    else:
        _download(
            trial,
            attempt,
            {
                p: root / p.removeprefix(prefix)
                for p in paths
                if p.startswith(prefix) and _trace(p.removeprefix(prefix))
            },
        )
    identity = {
        "task_id": task,
        "family": family or task,
        "task_version_id": info["task_version_id"],
        "task_content_hash": src["source_hash"],
        "trial_id": trial,
        "attempt": info["attempts"],
        "source": source,
        "split": split,
    }
    (root / "trial.json").write_text(json.dumps(identity, indent=2) + "\n")

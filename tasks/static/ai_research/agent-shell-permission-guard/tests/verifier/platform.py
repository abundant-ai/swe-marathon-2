"""Small read-only platform observations emitted before any isolation prerequisite."""

import json
import os
import platform
from pathlib import Path
from typing import Any

from .contracts import EvaluationError

REQUIRED_CAPABILITIES = {
    "CHOWN": 0,
    "DAC_OVERRIDE": 1,
    "KILL": 5,
    "SETGID": 6,
    "SETUID": 7,
    "SYS_CHROOT": 18,
    "SYS_ADMIN": 21,
}


def bounded_metadata(path: Path, limit: int = 2048) -> str | dict[str, Any]:
    """Read a bounded exposed metadata value; absence is an observation, not a pass."""
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            value = stream.read(limit + 1)
        return (
            value
            if len(value) <= limit
            else {"truncated": True, "prefix": value[:limit]}
        )
    except OSError as error:
        return {"error": type(error).__name__, "errno": error.errno}


def platform_metadata() -> dict[str, Any]:
    """Collect capabilities, exposed cgroup controls and CPU metadata without mutations.

    This is deliberately not a functional capability test. In particular a
    writable-looking cgroup path does not prove task ownership, delegation,
    admission or actual enforcement. The result stays below 32 KiB.
    """
    result: dict[str, Any] = {
        "stage": "read-only startup inventory",
        "functional_isolation_proven": False,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "kernel": platform.release()[:256],
        "uid": os.geteuid(),
        "mutations": 0,
    }
    if result["platform"] != "Linux":
        return result
    try:
        status_text = bounded_metadata(Path("/proc/self/status"), 8192)
        if not isinstance(status_text, str):
            raise ValueError(  # noqa: TRY004 - malformed metadata is an invalid observed value.
                "Process status is unavailable or exceeds its metadata bound"
            )
        status = dict(
            line.split(":", 1) for line in status_text.splitlines() if ":" in line
        )
        effective = int(status["CapEff"].strip(), 16)
        result["effective_capabilities_hex"] = status["CapEff"].strip()
        result["missing_required_capabilities"] = [
            name
            for name, bit in REQUIRED_CAPABILITIES.items()
            if not effective & (1 << bit)
        ]
        result["host_seccomp"] = status.get("Seccomp", "unknown").strip()
        result["cpu_affinity"] = sorted(os.sched_getaffinity(0))[:1024]
        result["cgroup_membership"] = bounded_metadata(Path("/proc/self/cgroup"))
        mounts = []
        with Path("/proc/self/mountinfo").open() as stream:
            for index, line in enumerate(stream):
                if index >= 4096:
                    result["mount_inventory_truncated"] = True
                    break
                if len(line) > 8192:
                    continue
                left, right = line.split(" - ", 1)
                if right.split()[0] != "cgroup2":
                    continue
                fields = left.split()
                root = Path(
                    fields[4]
                    .replace("\\040", " ")
                    .replace("\\011", "\t")
                    .replace("\\012", "\n")
                    .replace("\\134", "\\")
                )
                controls = {
                    name: bounded_metadata(root / name, 512)
                    for name in (
                        "cgroup.type",
                        "cgroup.controllers",
                        "cgroup.subtree_control",
                        "cpu.max",
                        "memory.max",
                        "pids.max",
                    )
                }
                mounts.append(
                    {
                        "mount_root": fields[3][:1024],
                        "mountpoint": str(root)[:1024],
                        "options": fields[5][:256],
                        "super_options": right.split()[2][:256],
                        "controls": controls,
                        "write_access_advisory_only": os.access(root, os.W_OK),
                    }
                )
                if len(mounts) >= 4:
                    result["cgroup_mounts_truncated"] = True
                    break
        result["cgroup2_mounts"] = mounts
    except (OSError, ValueError, KeyError, IndexError) as error:
        result["metadata_error"] = {
            "kind": type(error).__name__,
            "detail": str(error)[:256],
        }
    if len(json.dumps(result).encode()) > 32768:
        return {
            key: result[key]
            for key in (
                "stage",
                "functional_isolation_proven",
                "platform",
                "architecture",
                "kernel",
                "uid",
                "mutations",
            )
        } | {"metadata_error": "Inventory exceeded 32 KiB; full readiness is invalid"}
    return result


def require_platform_metadata(metadata: dict[str, Any]) -> None:
    """Reject observed missing prerequisites without inventing a privilege fallback."""
    if (
        metadata.get("platform") != "Linux"
        or metadata.get("uid") != 0
        or "metadata_error" in metadata
    ):
        raise EvaluationError("Required Linux root capability metadata is unavailable")
    if metadata.get("missing_required_capabilities"):
        raise EvaluationError(
            "Required Linux capabilities are absent: "
            + ", ".join(metadata["missing_required_capabilities"])
        )

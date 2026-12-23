"""UNRUN native harness for a fresh, dedicated exact-source grading container.

Compile native_resource_probe.c in the matching agent image, then place the binary
outside /app in a fresh grading image. Run only under the root-owned heavy lane,
with an outer 120-second container deadline. No package includes checks/.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import pwd
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType


def cgroup_observation() -> dict:
    """Read cgroup counters and advisory delegation permissions without writes.

    Returns:
        Available cgroup-v2 metadata or a diagnostic. Permission bits/access
        checks do not establish that a usable delegated subtree exists.
    """
    root = Path("/sys/fs/cgroup")
    observed = {}
    for name in (
        "cgroup.controllers",
        "cgroup.subtree_control",
        "memory.current",
        "memory.max",
        "memory.events",
    ):
        try:
            observed[name] = (root / name).read_text()[:4096]
        except OSError as error:
            observed[name] = type(error).__name__
    observed["directory_write_access_advisory"] = os.access(root, os.W_OK)
    observed["cgroup_procs_write_access_advisory"] = os.access(
        root / "cgroup.procs", os.W_OK
    )
    try:
        observed["read_only_mount"] = bool(os.statvfs(root).f_flag & os.ST_RDONLY)
    except OSError as error:
        observed["read_only_mount"] = type(error).__name__
    observed["delegation_proven"] = False
    for name in ("oom_score_adj", "status"):
        try:
            text = (Path("/proc/self") / name).read_text()
            observed["parent_" + name] = (
                text
                if name == "oom_score_adj"
                else [line for line in text.splitlines() if line.startswith("CapEff:")]
            )
        except OSError as error:
            observed["parent_" + name] = type(error).__name__
    return observed


def native_case(
    verifier: ModuleType, user: pwd.struct_passwd, lane_uids: list[int], mode: str
) -> dict:
    """Run the compiled toy payload through the exact trusted launcher/cleanup.

    Args:
        verifier: Hash-checked /tests/verify.py module from this fresh image.
        user: One unused dedicated exi lane account.
        lane_uids: Stable CPU/lane ordering for all four accounts.
        mode: core, pressure, sigkill or timeout. Pressure touches bounded data;
            sigkill/timeout intentionally exercise outcome attribution.

    Returns:
        Payload diagnostics or the observed expected infrastructure/timeout result.
    """
    work = tempfile.mkdtemp(prefix="native-probe-", dir=verifier.RUNS)
    try:
        os.chmod(work, 0o700)
        for name, data in (("input", b"toy"), ("options.json", b"{}")):
            path = Path(work) / name
            path.write_bytes(data)
            os.chown(path, user.pw_uid, user.pw_gid)
        os.chown(work, user.pw_uid, user.pw_gid)
        case = {
            "dir": mode,
            "schemas": False,
            "input": "input",
            "gold": {"kind": "bits"},
            "limit": 1 if mode == "timeout" else 10,
        }
        try:
            output, status, elapsed = verifier.run_codec(case, work, user, lane_uids)
        except verifier.GradingError as error:
            return {
                "mode": mode,
                "passed": mode == "sigkill" and "attributable" in str(error),
                "infrastructure": str(error),
            }
        if mode == "timeout":
            return {
                "mode": mode,
                "passed": status == "timeout" and output is None,
                "status": status,
                "seconds": elapsed,
            }
        if mode == "sigkill":
            return {"mode": mode, "passed": False, "status": status}
        payload = json.loads(output) if output is not None else {}
        return {
            "mode": mode,
            "passed": status == "ok" and payload.get("passed") is True,
            "status": status,
            "seconds": elapsed,
            "payload": payload,
        }
    finally:
        if not verifier.remove_tree(work):
            raise RuntimeError("probe work directory cleanup failed")


def main() -> int:
    """Run only after explicit fresh-container/hash authorization; save a receipt.

    Returns:
        Zero if every bounded probe succeeds, one on a probe failure. Setup
        exceptions are infrastructure failures and must not be task scores.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-in-dedicated-grader", action="store_true")
    parser.add_argument("--expected-verifier", required=True)
    parser.add_argument("--probe-binary", type=Path, required=True)
    parser.add_argument("--expected-probe", required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    if not (
        args.run_in_dedicated_grader
        and os.environ.get("EXI_NATIVE_PROBE_ALLOWED") == "1"
        and sys.platform == "linux"
        and os.geteuid() == 0
        and Path("/.dockerenv").exists()
    ):
        raise RuntimeError(
            "explicit dedicated Linux container authorization is required"
        )
    app = Path("/app")
    if not app.is_dir() or list(app.iterdir()):
        raise RuntimeError(
            "/app must be empty; never replace a submission or running task"
        )
    source = Path("/tests/verify.py")
    if hashlib.sha256(source.read_bytes()).hexdigest() != args.expected_verifier:
        raise RuntimeError("grading image verifier differs from reviewed bytes")
    binary = args.probe_binary.read_bytes()
    if (
        not binary
        or len(binary) > 16 << 20
        or hashlib.sha256(binary).hexdigest() != args.expected_probe
    ):
        raise RuntimeError(
            "native payload hash/size differs from the reviewed build receipt"
        )
    spec = importlib.util.spec_from_file_location("exi_native_probe_verify", source)
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    users = [pwd.getpwnam(name) for name in verifier.RUN_USERS]
    if any(verifier.live_pids(user.pw_uid) for user in users):
        raise RuntimeError("a lane is already in use; preserve it")
    if not verifier.become_subreaper():
        raise RuntimeError("orphan adoption is unavailable")
    parent_adjustment = verifier.protect_self()
    os.makedirs(verifier.RUNS, mode=0o711, exist_ok=True)
    os.chmod(verifier.RUNS, 0o711)
    verifier.WRITABLE[:] = verifier.writable_dirs()
    executable = app / "exi"
    fd = os.open(
        executable, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755
    )
    with os.fdopen(fd, "wb") as stream:
        stream.write(binary)
    began = time.monotonic()
    before = cgroup_observation()
    lane_uids = [user.pw_uid for user in users]
    try:
        results = [
            native_case(verifier, users[0], lane_uids, mode)
            for mode in ("core", "sigkill", "timeout")
        ]

        def concurrent_case(user: pwd.struct_passwd) -> dict:
            """Use one exclusive account for a bounded concurrent pressure payload."""
            return native_case(verifier, user, lane_uids, "pressure")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results += list(pool.map(concurrent_case, users))
        after = cgroup_observation()
        if any(verifier.live_pids(user.pw_uid) for user in users):
            raise RuntimeError("native probe left a lane process")
        receipt = {
            "verifier_sha256": args.expected_verifier,
            "probe_sha256": args.expected_probe,
            "results": results,
            "passed": all(result["passed"] for result in results),
            "seconds": time.monotonic() - began,
            "cgroup_before": before,
            "cgroup_after": after,
            "parent_oom_score_adj_before_cases": parent_adjustment,
            "kernel_release": os.uname().release,
            "architecture": os.uname().machine,
            "max_private_touch_bytes": 4 * 32 * (1 << 20),
            "scope": "Bounded native feature/load observations; not full grading-window capacity, 6GiB RSS proof, or Oddish baselines.",
        }
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        with args.receipt.open("x") as stream:
            json.dump(receipt, stream, indent=2)
            stream.write("\n")
        return 0 if receipt["passed"] else 1
    finally:
        executable.unlink()


if __name__ == "__main__":
    raise SystemExit(main())

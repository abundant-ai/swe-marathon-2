"""Single-threaded isolated worker launcher invoked via Popen without preexec_fn.

Starts under `-I` with root-owned `cwd`, `HOME`, and `TMPDIR`, applies resource
limits (never RLIMIT_AS), drops privileges to `(uid, gid)` with cleared
supplementary groups, installs the seccomp nonet filter, switches into the
candidate working directory, and execs the candidate command with the candidate
environment.
"""

from __future__ import annotations

import json
import os
import resource
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nonet  # noqa: E402

EXEC_ERRNO_MARKER = "__QGIS_EXEC_ERRNO__:"
INFRA_ERR_MARKER = "__QGIS_INFRA_ERR__:"


def main() -> int:
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        sys.stderr.write(f"{INFRA_ERR_MARKER}invalid _worker_exec invocation\n")
        return 126

    cfg = json.loads(sys.argv[1])
    cmd = sys.argv[3:]
    uid = int(cfg["uid"])
    gid = int(cfg["gid"])
    is_root = bool(cfg["is_root"])
    apply_nonet = bool(cfg["apply_nonet"])
    apply_rlimits = bool(cfg["apply_rlimits"])
    max_fsize = int(cfg["max_fsize"])
    max_nproc = int(cfg["max_nproc"])
    target_cwd = str(cfg["cwd"])
    target_env = {str(k): str(v) for k, v in cfg["env"].items()}

    try:
        if apply_rlimits:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_FSIZE, (max_fsize, max_fsize))
            if is_root:
                try:
                    _, hard = resource.getrlimit(resource.RLIMIT_NPROC)
                    limit = max_nproc if hard == resource.RLIM_INFINITY else min(max_nproc, hard)
                    resource.setrlimit(resource.RLIMIT_NPROC, (limit, limit))
                except OSError:
                    pass

        if is_root:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)

        if apply_nonet and (is_root or sys.platform == "linux"):
            nonet.install()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{INFRA_ERR_MARKER}{exc}\n")
        sys.stderr.flush()
        return 126

    try:
        os.chdir(target_cwd)
        os.environ.clear()
        os.environ.update(target_env)
        os.execvpe(cmd[0], cmd, target_env)
    except OSError as exc:
        err_no = exc.errno if exc.errno is not None else 1
        sys.stderr.write(f"{EXEC_ERRNO_MARKER}{err_no}: {exc}\n")
        sys.stderr.flush()
        return 127
    return 127


if __name__ == "__main__":
    raise SystemExit(main())

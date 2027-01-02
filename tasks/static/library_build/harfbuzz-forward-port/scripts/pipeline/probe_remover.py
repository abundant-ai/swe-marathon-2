"""Probe (remover-in-image), R3-M1: the sweep's removals in the agent image itself, on chains 1,200 levels deep.

Run by run_probes.py as root in a throwaway container of the agent image (no network), this file mounted read-only:
    python3 -I /opt/probe_remover.py
It prints one JSON line: the image's Python and the signature of its shutil._rmtree_safe_fd; whether shutil.rmtree
raises RecursionError on a chain of 1,200 levels (the defect the sweep no longer meets); then, with chains of 1,200
levels made as `dev` (by folder descriptor) in /tmp, /var/tmp, /dev/shm and /app/harfbuzz, the sweep's own
clear_spare (loaded from /usr/local/lib/fsmaint/fsmaint-sweep as a module, its main not run) and its remove_tree, each
timed, and whether every chain is gone.

Expected: the signature is (topfd, path, onexc) and shutil.rmtree raises RecursionError (the image's 3.12.3);
clear_spare removes the three chains outside the tree and remove_tree the one in it, each well within a second,
with no exception. Development tooling, never shipped.
"""

import importlib.machinery
import importlib.util
import inspect
import json
import os
import pwd
import shutil
import sys
import time

CHAIN = r"""
import os, sys
for top in sys.argv[1:]:
    os.makedirs(top, exist_ok=True)
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    for level in range(1200):
        os.mkdir("d", dir_fd=fd)
        child = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        if level % 100 == 0:
            os.close(os.open("f", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=child))
        os.close(fd)
        fd = child
    os.close(fd)
"""


def as_dev(*tops: str) -> int:
    import subprocess

    return subprocess.run(
        [
            "setpriv",
            "--reuid=dev",
            "--regid=dev",
            "--clear-groups",
            "--",
            "/usr/bin/python3",
            "-I",
            "-c",
            CHAIN,
            *tops,
        ],
        check=False,
    ).returncode


report: dict = {
    "python": sys.version.split()[0],
    "rmtree_safe_fd": str(inspect.signature(shutil._rmtree_safe_fd)),
}
as_dev("/tmp/old-chain")
try:
    shutil.rmtree("/tmp/old-chain")
    report["shutil_rmtree_1200"] = "removed"
except RecursionError:
    report["shutil_rmtree_1200"] = "RecursionError"
os.system("rm -rf /tmp/old-chain")  # GNU rm, a literal path, in a throwaway container
tops = (
    "/tmp/deep-chain",
    "/var/tmp/deep-chain",
    "/dev/shm/deep-chain",
    "/app/harfbuzz/deep-chain",
)
report["made_as_dev"] = as_dev(*tops)
loader = importlib.machinery.SourceFileLoader(
    "fsmaint_sweep", "/usr/local/lib/fsmaint/fsmaint-sweep"
)
spec = importlib.util.spec_from_loader("fsmaint_sweep", loader)
sweep = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
loader.exec_module(sweep)
started = time.time()
try:
    report["clear_spare_removed"] = sweep.clear_spare(pwd.getpwnam("dev").pw_uid)
except Exception as exc:  # noqa: BLE001 - recorded
    report["clear_spare_error"] = f"{exc.__class__.__name__}: {exc}"
report["clear_spare_seconds"] = round(time.time() - started, 3)
started = time.time()
parent = os.open("/app/harfbuzz", os.O_RDONLY | os.O_DIRECTORY)
try:
    sweep.remove_tree(parent, "deep-chain", time.time() + 60)
except Exception as exc:  # noqa: BLE001 - recorded
    report["remove_tree_error"] = f"{exc.__class__.__name__}: {exc}"
finally:
    os.close(parent)
report["remove_tree_seconds"] = round(time.time() - started, 3)
report["left"] = [top for top in tops if os.path.lexists(top)]
report["held"] = (
    not report["left"]
    and "clear_spare_error" not in report
    and "remove_tree_error" not in report
    and report["made_as_dev"] == 0
)
print(json.dumps(report))

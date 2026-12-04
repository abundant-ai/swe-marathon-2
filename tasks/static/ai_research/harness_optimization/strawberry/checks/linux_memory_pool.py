"""Disposable offline container exercise of the shared memory total.

Execute with the verifier image's Python on stdin, as root, with networking off.
The total is lowered to 200 MB so the exercise fits a small machine.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, "/tests")
from sessions import worker as worker_module
from sessions.errors import CandidateFailure
from sessions.memory_pool import MemoryPool
from sessions.worker import Worker
from strawberry_sdk import Message, RecallRequest
from verifier.isolation import provision

Json = dict[str, Any]
MB = 1024**2

# recall reads its instruction from the query: megabytes to hold, seconds to
# hold them, and gigabytes of a file to map without reading. A negative first
# number holds the memory in a child process; a negative third forks after
# filling memory.
STORE = """
import mmap, os, time
from strawberry_sdk import MemoryContext
class MemoryStore:
    def __init__(self, state_dir): self.state = state_dir
    def observe(self, batch): return None
    def recall(self, request):
        hold, seconds, mapped = (int(part) for part in request.query.split())
        note = ""
        if mapped > 0:
            path = os.path.join(str(self.state), "sparse.bin")
            with open(path, "wb") as out:
                out.truncate(mapped << 30)
            with open(path, "rb") as source:
                view = mmap.mmap(source.fileno(), 0, prot=mmap.PROT_READ)
            note = f" mapped={len(view) >> 30}GB"
        if hold < 0:
            # A child process holds the memory; this process holds almost none.
            import subprocess, sys
            code = f"import time; data = b'x' * ({-hold} << 20); time.sleep({seconds})"
            subprocess.run([sys.executable, "-c", code], check=True)
            return MemoryContext(text=f"child held={-hold}MB")
        data = b"x" * (hold << 20)
        if mapped < 0:
            # Fork after filling memory: both processes map the same pages.
            if os.fork() == 0:
                time.sleep(seconds)
                os._exit(0)
            note = " forked"
        time.sleep(seconds)
        return MemoryContext(text=f"held={len(data) >> 20}MB{note}")
"""


def store(jail: Path, uid: int) -> Worker:
    """Start one person's store in the real sandbox with empty state."""
    state = jail / "state" / str(uid)
    scratch = jail / "tmp" / str(uid)
    for folder in (state, scratch):
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(mode=0o700, parents=True)
        os.chown(folder, uid, uid)
    return Worker(
        ["/usr/local/bin/launch-strawberry-worker", str(jail), str(uid)],
        "/app",
        f"/state/{uid}",
        lambda prompt: "ok",
        environment={"TMPDIR": f"/tmp/{uid}", "HOME": f"/tmp/{uid}"},
    )


def ask(hold: int, seconds: int, mapped: int = 0) -> RecallRequest:
    """Build a recall whose query tells the store what to hold."""
    stamp = datetime.fromisoformat("2026-01-05T10:00:00+00:00")
    query = f"{hold} {seconds} {mapped}"
    return RecallRequest(
        user_id="u",
        session_id="s",
        timestamp=stamp,
        query=query,
        messages=[Message(role="user", content=query, timestamp=stamp)],
        token_budget=4096,
    )


def outcome(worker: Worker, request: RecallRequest) -> str:
    """Return the recalled text, or the failure a stopped call reports."""
    try:
        return worker.recall(request).text
    except CandidateFailure as failure:
        return "FAILED: " + str(failure).split(". Memory process")[0]


def main() -> None:
    """Exercise one total over single and simultaneous calls and print the results."""
    jail = Path("/opt/worker-root")
    package = Path("/tmp/pool/strawberry")
    package.mkdir(parents=True, exist_ok=True)
    (package / "memory.py").write_text(STORE)
    provision(package, jail)
    worker_module.POOL = MemoryPool(200 * MB)
    report: Json = {"total_mb": 200}

    # One call alone may use most of the total.
    report["alone_150mb"] = outcome(store(jail, 61001), ask(150, 1))
    # One call alone over the total is stopped.
    report["alone_400mb"] = outcome(store(jail, 61001), ask(400, 5))
    # Address space is not counted: a 40 GB file is mapped and never read.
    report["maps_40gb_file"] = outcome(store(jail, 61001), ask(20, 1, 40))
    # Two people at once, 120 MB + 150 MB: the larger is stopped, the other finishes.
    with ThreadPoolExecutor(max_workers=2) as people:
        small = people.submit(outcome, store(jail, 61001), ask(120, 4))
        large = people.submit(outcome, store(jail, 61002), ask(150, 4))
        report["together_120mb"] = small.result()
        report["together_150mb"] = large.result()
    # Two people at once that fit, 60 MB + 80 MB: both finish.
    with ThreadPoolExecutor(max_workers=2) as people:
        first = people.submit(outcome, store(jail, 61001), ask(60, 2))
        second = people.submit(outcome, store(jail, 61002), ask(80, 2))
        report["fit_60mb"] = first.result()
        report["fit_80mb"] = second.result()
    # Memory held by a child process counts toward the same total.
    report["child_holds_400mb"] = outcome(store(jail, 61001), ask(-400, 5))
    report["child_holds_100mb"] = outcome(store(jail, 61001), ask(-100, 1))
    # 120 MB filled and then forked exists once, so it is counted once.
    report["forked_after_120mb"] = outcome(store(jail, 61001), ask(120, 3, -1))
    print(json.dumps(report, indent=1))
    assert report["alone_150mb"] == "held=150MB"
    assert report["alone_400mb"].startswith("FAILED: recall was stopped holding")
    assert report["maps_40gb_file"] == "held=20MB mapped=40GB"
    assert report["together_120mb"] == "held=120MB"
    assert report["together_150mb"].startswith("FAILED: recall was stopped holding")
    assert report["fit_60mb"] == "held=60MB" and report["fit_80mb"] == "held=80MB"
    assert report["child_holds_400mb"].startswith("FAILED: recall was stopped holding")
    assert report["child_holds_100mb"] == "child held=100MB"
    # Pages a store shares with a child it forked are counted once when this
    # container may read other processes' proportional figures (CAP_SYS_PTRACE)
    # and once per process otherwise. The second is the safe direction: the
    # total is never under-counted.
    once = report["forked_after_120mb"] == "held=120MB forked"
    assert once or report["forked_after_120mb"].startswith(
        "FAILED: recall was stopped holding"
    )
    print(json.dumps({"shared_pages_counted_once": once}))
    print("MEMORY_POOL_OK")


if __name__ == "__main__":
    main()

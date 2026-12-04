"""One total of memory in use, shared by every memory call in progress."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sessions import worker as worker_module
from sessions.errors import CandidateFailure, MemoryTimeout
from sessions.memory_pool import MemoryPool, group_in_use, in_use
from sessions.worker import Worker
from strawberry_sdk import Message, RecallRequest

ROOT = Path(__file__).resolve().parents[1]
STAMP = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
GB = 1024**3


def test_in_use_counts_memory_the_kernel_cannot_drop(tmp_path: Path) -> None:
    """Add anonymous and shared memory; leave out mapped files and absent processes."""
    entry = tmp_path / "41"
    entry.mkdir()
    (entry / "status").write_text(
        "Name:\tpython\nVmSize:\t99999999 kB\nVmRSS:\t  900000 kB\n"
        "RssAnon:\t  300000 kB\nRssFile:\t  500000 kB\nRssShmem:\t  100000 kB\n"
    )
    assert in_use(41, tmp_path) == 400000 * 1024
    assert in_use(42, tmp_path) == 0


def test_group_in_use_counts_child_processes(tmp_path: Path) -> None:
    """Add up a worker and its children, charging pages they share only once.

    Args:
        tmp_path: Stand-in process table with two groups.
    """

    def process(pid: int, group: int, anon: int, pss: int | None) -> None:
        """Write the three files the pool reads for one process."""
        entry = tmp_path / str(pid)
        entry.mkdir()
        (entry / "stat").write_text(f"{pid} (py (pool) x) S 1 {group} {group} 0\n")
        (entry / "status").write_text(f"RssAnon:\t{anon} kB\nRssShmem:\t0 kB\n")
        if pss is not None:
            (entry / "smaps_rollup").write_text(
                f"Rss:\t{anon} kB\nPss_Anon:\t{pss} kB\nPss_Shmem:\t0 kB\n"
            )

    # A worker alone is measured from its status file.
    process(50, 50, 300, 250)
    # A worker that forked: both map the same 400 kB and each is charged half,
    # and a child whose kernel reports no proportional figure counts in full.
    process(60, 60, 400, 200)
    process(61, 60, 400, 200)
    process(62, 60, 100, None)
    (tmp_path / "self").mkdir()
    assert group_in_use(50, tmp_path) == 300 * 1024
    assert group_in_use(60, tmp_path) == 500 * 1024
    assert group_in_use(70, tmp_path) == 0
    assert group_in_use(60, tmp_path / "missing") == 0


def test_sweep_ends_only_the_largest_until_the_total_fits() -> None:
    """Leave everyone alone under the total; over it, end the largest first."""
    sizes = {1: 9 * GB, 2: 7 * GB, 3: 5 * GB}
    ended: list[int] = []
    pool = MemoryPool(24 * GB, sizes.__getitem__, ended.append, interval=0)
    for pid in sizes:
        pool.admit(pid)
    pool.sweep()
    assert ended == [] and pool.stopped(1) is None

    sizes[2] = 12 * GB  # 26 GB together
    pool.sweep()
    assert ended == [2] and pool.stopped(2) == 12 * GB
    assert pool.stopped(1) is None and pool.stopped(3) is None

    # The ended process no longer counts, and one process may hold the whole total.
    sizes[1] = 19 * GB
    pool.sweep()
    assert ended == [2]
    pool.release(2)
    assert pool.stopped(2) is None


def test_call_stopped_for_memory_fails_as_the_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report the memory total, not a timeout or a crash, through the real protocol."""
    package = tmp_path / "app" / "strawberry"
    package.mkdir(parents=True)
    (tmp_path / "state").mkdir()
    (package / "memory.py").write_text(
        "import time\n"
        "from strawberry_sdk import MemoryContext\n"
        "class MemoryStore:\n"
        "    def __init__(self, state_dir): pass\n"
        "    def observe(self, batch): return None\n"
        "    def recall(self, request):\n"
        "        time.sleep(30)\n"
        "        return MemoryContext(text='late')\n"
    )
    pool = MemoryPool(24 * GB, lambda _pid: 25 * GB, interval=0.02)
    monkeypatch.setattr(worker_module, "POOL", pool)
    store = Worker(
        [sys.executable, str(ROOT / "common/worker_main.py")],
        str(tmp_path / "app"),
        str(tmp_path / "state"),
        lambda prompt: "ok",
        environment={"PYTHONPATH": str(ROOT / "common")},
    )
    ask = RecallRequest(
        user_id="u",
        session_id="s",
        timestamp=STAMP,
        query="What changed?",
        messages=[Message(role="user", content="What changed?", timestamp=STAMP)],
        token_budget=4096,
    )
    with pytest.raises(CandidateFailure) as caught:
        store.recall(ask)
    assert not isinstance(caught.value, MemoryTimeout)
    assert f"passed {24 * GB} bytes together" in str(caught.value)
    assert f"holding {25 * GB} bytes" in str(caught.value)

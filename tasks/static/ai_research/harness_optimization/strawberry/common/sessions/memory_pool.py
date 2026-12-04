"""One memory limit shared by every memory process running at the same moment.

A memory process is counted with the child processes it started.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

from process_rules import end_group

# Seconds between measurements. A process cannot touch enough new memory in
# this time to use up the room the verifier keeps above the limit.
SWEEP_SECONDS = 0.05


def in_use(pid: int, proc: Path = Path("/proc")) -> int:
    """Measure the memory one process holds that cannot be given back to disk.

    Args:
        pid: Process to measure.
        proc: Root of the kernel's process table.
    Returns:
        Bytes of anonymous and shared memory resident for the process. Pages of
        mapped files are left out: the kernel can drop them. 0 when the process
        has ended or the platform has no such table.
    """
    try:
        lines = (proc / str(pid) / "status").read_text().splitlines()
    except OSError:
        return 0
    kilobytes = 0
    for line in lines:
        name, _, rest = line.partition(":")
        if name in ("RssAnon", "RssShmem"):
            kilobytes += int(rest.split()[0])
    return kilobytes * 1024


def shared_fairly(pid: int, proc: Path = Path("/proc")) -> int:
    """Measure one process, dividing pages it shares with others among them.

    After a fork the parent and child map the same pages until one of them
    writes. Counting those pages once for each process would charge a worker
    twice for memory that exists once.

    Args:
        pid: Process to measure.
        proc: Root of the kernel's process table.
    Returns:
        Bytes of proportional anonymous and shared memory. Falls back to
        in_use() where the proportional figures cannot be read: an older
        kernel, or a container without CAP_SYS_PTRACE. Shared pages are then
        counted once for each process, which over-counts and never
        under-counts.
    """
    try:
        lines = (proc / str(pid) / "smaps_rollup").read_text().splitlines()
    except OSError:
        return in_use(pid, proc)
    found = {}
    for line in lines:
        name, _, rest = line.partition(":")
        if name in ("Pss_Anon", "Pss_Shmem"):
            found[name] = int(rest.split()[0])
    if len(found) < 2:
        return in_use(pid, proc)
    return sum(found.values()) * 1024


def group_in_use(group: int, proc: Path = Path("/proc")) -> int:
    """Measure a memory process together with every child process it started.

    A worker cannot leave its process group (process_rules.py), so the group
    is everything the worker started and nothing else.

    Args:
        group: Process group ID, which is the worker's own process ID.
        proc: Root of the kernel's process table.
    Returns:
        Bytes the group holds that cannot be given back to disk. A worker with
        no children is measured by in_use(); a group of several is measured by
        shared_fairly(). 0 when the group has ended or there is no such table.
    """
    members = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except OSError:
            continue
        # After the command name, which may hold spaces: state, parent, group.
        fields = stat.rpartition(")")[2].split()
        if len(fields) > 2 and fields[2] == str(group):
            members.append(int(entry.name))
    measure = in_use if len(members) == 1 else shared_fairly
    return sum(measure(pid, proc) for pid in members)


class MemoryPool:
    """Hold the processes admitted to it under one total of memory in use."""

    def __init__(
        self,
        limit: int,
        measure: Callable[[int], int] = group_in_use,
        stop: Callable[[int], None] = end_group,
        interval: float = SWEEP_SECONDS,
    ) -> None:
        """Set the shared total and how processes are measured and stopped.

        Args:
            limit: Bytes all admitted processes may hold together.
            measure: Returns the bytes one process holds.
            stop: Ends one process.
            interval: Seconds between measurements; 0 or less starts no
                background measuring, for checks that call sweep themselves.
        """
        self.limit = limit
        self.measure = measure
        self.stop = stop
        self.interval = interval
        self._lock = threading.Lock()
        self._admitted: set[int] = set()
        self._stopped: dict[int, int] = {}
        self._watching = False

    def admit(self, pid: int) -> None:
        """Count a newly started memory process toward the total."""
        with self._lock:
            self._admitted.add(pid)
            self._stopped.pop(pid, None)
            start = not self._watching and self.interval > 0
            if start:
                self._watching = True
        if start:
            threading.Thread(target=self._watch, daemon=True).start()

    def release(self, pid: int) -> None:
        """Stop counting a process once its call is over."""
        with self._lock:
            self._admitted.discard(pid)
            self._stopped.pop(pid, None)

    def stopped(self, pid: int) -> int | None:
        """Report whether this pool ended a process for memory.

        Returns:
            Bytes the process held when it was ended, or None if the pool did
            not end it.
        """
        with self._lock:
            return self._stopped.get(pid)

    def sweep(self) -> None:
        """Measure every admitted process and end the largest while over the total."""
        with self._lock:
            sizes = {pid: self.measure(pid) for pid in self._admitted}
            total = sum(sizes.values())
            while total > self.limit and sizes:
                largest = max(sizes, key=sizes.__getitem__)
                self._stopped[largest] = sizes[largest]
                self._admitted.discard(largest)
                self.stop(largest)
                total -= sizes.pop(largest)

    def _watch(self) -> None:
        """Measure for as long as the verifier runs."""
        while True:
            self.sweep()
            time.sleep(self.interval)

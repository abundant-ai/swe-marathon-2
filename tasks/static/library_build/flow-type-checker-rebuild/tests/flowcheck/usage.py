"""Memory of a group of processes, measured the same way while recording and while checking.

Only /proc/PID/status is read, because it is readable for every process. The memory of a group is
the sum of each process's private resident pages (RssAnon) plus, once, the largest shared resident
size (RssFile + RssShmem) among them: a heap that a parent and its workers map together, and the
program's own code, are counted once rather than once per process. Where the status file does not
split resident memory that way, the resident sizes (VmRSS) are summed, which counts shared pages
once per process and so can only overstate the memory.
"""

import os


def _status(pid):
    out = {}
    with open(f"/proc/{pid}/status", encoding="utf-8") as h:
        for line in h:
            key, _, rest = line.partition(":")
            out[key] = rest.split()
    return out


def processes(uid=None, session=None):
    """Process ids whose real uid is `uid`, or whose session is `session`."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            if uid is not None:
                if int(_status(pid)["Uid"][0]) == uid:
                    found.append(pid)
            elif session is not None:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as h:
                    fields = h.read().rsplit(")", 1)[1].split()
                if int(fields[3]) == session:
                    found.append(pid)
        except (OSError, ValueError, KeyError, IndexError):
            continue
    return found


def memory(pids):
    """(bytes, method) for the processes `pids`; a process that has ended counts 0."""
    private = shared = plain = 0
    split = True
    for pid in pids:
        try:
            st = _status(pid)
            plain += int(st["VmRSS"][0]) * 1024
        except (OSError, ValueError, KeyError, IndexError):
            # ended, or a zombie whose memory is already released
            continue
        try:
            private += int(st["RssAnon"][0]) * 1024
            shared = max(
                shared, (int(st["RssFile"][0]) + int(st["RssShmem"][0])) * 1024
            )
        except (KeyError, IndexError, ValueError):
            split = False
    if split:
        return private + shared, "rss-split"
    return plain, "rss-sum"

"""Record the program folder at the end of the work, before it is copied out.

Every process of the working user is stopped first (SIGSTOP, never a kill), and the scan is repeated until a pass
finds no process it had not already stopped, so the folder cannot change while it is read. The folder is then walked
without following links. An entry that is not a regular file or folder (a link, a FIFO, a socket, a device) is removed
and its path recorded, because such an entry cannot be copied; so is a file that would take the folder past 200 MB,
which is the program's size limit. Files are opened without following links and without blocking, and checked again
after opening. The size and SHA-256 of every regular file are written to OUT/manifest.json.
"""

import hashlib
import json
import os
import pwd
import signal
import stat
import sys

FOLDER = "/app/witness"
OUT = "/var/lib/witness-collect/out"
USER = "dev"
MAX_ENTRIES = 10000
MAX_BYTES = 200 * 1024 * 1024
STOP_PASSES = 50


def stop_user(name):
    try:
        uid = pwd.getpwnam(name).pw_uid
    except KeyError:
        return
    stopped = set()
    for _ in range(STOP_PASSES):
        fresh = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or pid in stopped:
                continue
            try:
                with open("/proc/%s/status" % pid) as h:
                    if "\nUid:\t%d\t" % uid not in h.read():
                        continue
                os.kill(int(pid), signal.SIGSTOP)
            except OSError:
                continue
            stopped.add(pid)
            fresh += 1
        if not fresh:
            return


def _hash(path, budget):
    """(size, sha256) of a regular file opened without following a link or blocking, or None when the entry is not a
    regular file once open, or is larger than budget bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > budget:
            return None
        h = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > budget:
                return None
            h.update(chunk)
        return size, h.hexdigest()
    finally:
        os.close(fd)


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def main():
    stop_user(USER)
    files, removed = {}, []
    count = total = 0
    if os.path.isdir(FOLDER) and not os.path.islink(FOLDER):
        for root, dirs, names in os.walk(FOLDER, followlinks=False):
            for name in list(dirs) + names:
                count += 1
                p = os.path.join(root, name)
                rel = os.path.relpath(p, FOLDER)
                if count > MAX_ENTRIES:
                    removed.append("more than %d entries" % MAX_ENTRIES)
                    break
                try:
                    mode = os.lstat(p).st_mode
                except OSError:
                    continue
                if stat.S_ISDIR(mode):
                    continue
                got = _hash(p, MAX_BYTES - total) if stat.S_ISREG(mode) else None
                if got is None:
                    _remove(p)
                    removed.append(rel)
                    if name in dirs:
                        dirs.remove(name)
                    continue
                total += got[0]
                files[rel] = {"size": got[0], "sha256": got[1]}
            if count > MAX_ENTRIES:
                break
    os.makedirs(OUT, mode=0o755, exist_ok=True)
    with open(os.path.join(OUT, "manifest.json"), "w") as h:
        json.dump({"files": files, "removed": removed}, h, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

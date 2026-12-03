"""Record the program folder at the end of the work, before it is copied out.

Every process of the working user is stopped first (SIGSTOP, never a kill), so the folder cannot change while it is
read. The folder is then walked without following links. An entry that is not a regular file or folder (a link, a
FIFO, a socket, a device) is removed and its path recorded, because such an entry cannot be copied; the size and
SHA-256 of every regular file are written to OUT/manifest.json.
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


def stop_user(name):
    try:
        uid = pwd.getpwnam(name).pw_uid
    except KeyError:
        return
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/status" % pid) as h:
                if "\nUid:\t%d\t" % uid in h.read():
                    os.kill(int(pid), signal.SIGSTOP)
        except OSError:
            continue


def main():
    stop_user(USER)
    files, removed = {}, []
    count = 0
    if os.path.isdir(FOLDER) and not os.path.islink(FOLDER):
        for root, dirs, names in os.walk(FOLDER, followlinks=False):
            for name in list(dirs) + names:
                count += 1
                p = os.path.join(root, name)
                rel = os.path.relpath(p, FOLDER)
                if count > MAX_ENTRIES:
                    removed.append("more than %d entries" % MAX_ENTRIES)
                    break
                mode = os.lstat(p).st_mode
                if stat.S_ISDIR(mode):
                    continue
                if not stat.S_ISREG(mode):
                    os.unlink(p)
                    removed.append(rel)
                    if name in dirs:
                        dirs.remove(name)
                    continue
                h = hashlib.sha256()
                size = 0
                with open(p, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                        size += len(chunk)
                files[rel] = {"size": size, "sha256": h.hexdigest()}
            if count > MAX_ENTRIES:
                break
    os.makedirs(OUT, mode=0o755, exist_ok=True)
    with open(os.path.join(OUT, "manifest.json"), "w") as h:
        json.dump({"files": files, "removed": removed}, h, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

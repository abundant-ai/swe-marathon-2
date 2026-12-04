"""Stage the reference implementation's release archive into solution/release/.

usage: python3 -I scripts/stage_oracle.py

Fetches ty 1.0.0's official ty-x86_64-unknown-linux-musl.tar.gz (15,583,375 bytes) from the
project's GitHub release and keeps it only if its SHA-256 equals the published digest.
solution/release/ is git-ignored; the archive enters the uploaded bundle through
scripts/package.py.
"""

import hashlib
import os
import sys
import urllib.request

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://github.com/astral-sh/ty/releases/download/1.0.0/ty-x86_64-unknown-linux-musl.tar.gz"
SHA256 = "7a934359c6a7115f0e4ca2c3634b385ec1ef087ba6d7f07b84d2e6ab2240a884"
SIZE = 15583375
DEST = os.path.join(TASK, "solution", "release", "ty-x86_64-unknown-linux-musl.tar.gz")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if os.path.exists(DEST) and digest(DEST) == SHA256:
        print(f"already staged: {DEST}")
        return 0
    os.makedirs(os.path.dirname(DEST), exist_ok=True)
    tmp = DEST + ".part"
    src = sys.argv[1] if len(sys.argv) > 1 else None
    if src:
        with open(src, "rb") as r, open(tmp, "wb") as out:
            out.write(r.read(SIZE + 1))
    else:
        with urllib.request.urlopen(URL, timeout=120) as r, open(tmp, "wb") as out:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                if out.tell() > SIZE:
                    break
    got, size = digest(tmp), os.path.getsize(tmp)
    if got != SHA256 or size != SIZE:
        os.unlink(tmp)
        sys.exit(f"digest {got} (size {size}), expected {SHA256} (size {SIZE})")
    os.rename(tmp, DEST)
    print(f"staged {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

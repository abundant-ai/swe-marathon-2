"""Stage the reference implementation's release archive into solution/release/.

usage: python3 -I scripts/stage_oracle.py

Fetches Flow 0.343.0's official linux64 release archive (39,606,873 bytes) from the project's
GitHub release and keeps it only if its SHA-256 equals the published digest. solution/release/ is
git-ignored; the archive enters the uploaded bundle through scripts/package.py.
"""

import hashlib
import os
import sys
import urllib.request

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = (
    "https://github.com/meta/flow/releases/download/v0.343.0/flow-linux64-v0.343.0.zip"
)
SHA256 = "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a"
SIZE = 39606873
DEST = os.path.join(TASK, "solution", "release", "flow-linux64-v0.343.0.zip")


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

"""Stages the Envoy Gateway v1.10.0 release tarball (linux amd64, 70,240,397 bytes) into the
git-ignored solution/egref/ folder, from the official release, checked by sha256. Run before
packaging; the reference solution installs it into /app/portreeve.

    python3 scripts/stage_oracle.py
"""

import hashlib
import os
import sys
import urllib.request

URL = (
    "https://github.com/envoyproxy/gateway/releases/download/v1.10.0/"
    "envoy-gateway_v1.10.0_linux_amd64.tar.gz"
)
SHA256 = "313a92e629861ccdee71335571366fbe62b50800a3b48bd291306fb0d8d4ea8c"
DEST = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..",
    "solution",
    "egref",
    "envoy-gateway_v1.10.0_linux_amd64.tar.gz",
)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if os.path.exists(DEST) and sha256(DEST) == SHA256:
        print("already staged")
        return 0
    os.makedirs(os.path.dirname(DEST), exist_ok=True)
    tmp = DEST + ".part"
    with urllib.request.urlopen(URL, timeout=600) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    got = sha256(tmp)
    if got != SHA256:
        os.unlink(tmp)
        print(f"sha256 mismatch: {got}")
        return 1
    os.replace(tmp, DEST)
    print(f"staged {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

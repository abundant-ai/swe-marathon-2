"""Unpack the release build `flow` from Flow's official release archive.

usage: python3 -I unpack_release.py ARCHIVE DEST
"""

import os
import shutil
import sys
import zipfile


def main():
    archive, dest = sys.argv[1:3]
    with zipfile.ZipFile(archive) as z:
        names = [
            n
            for n in z.namelist()
            if n.rstrip("/").split("/")[-1] == "flow" and not n.endswith("/")
        ]
        if len(names) != 1:
            sys.exit(f"expected one `flow` in the archive, found {names!r}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with z.open(names[0]) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.chmod(dest, 0o755)
    with open(dest, "rb") as h:
        if h.read(4) != b"\x7fELF":
            sys.exit(f"{dest} is not an ELF program")


if __name__ == "__main__":
    main()

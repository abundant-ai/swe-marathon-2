"""Unpacks one release archive (tar.xz) into a directory, dropping its top-level folder."""

import sys
import tarfile


def main():
    archive, dest = sys.argv[1], sys.argv[2]
    with tarfile.open(archive) as t:
        members = []
        for m in t.getmembers():
            parts = m.name.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            m.name = parts[1]
            members.append(m)
        t.extractall(dest, members=members, filter="data")


if __name__ == "__main__":
    main()

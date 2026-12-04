"""Stage the reference implementation's release archive and its source into solution/.

usage: python3 -I scripts/stage_oracle.py [--source-tarball PATH]

1. solution/release/flow-linux64-v0.343.0.zip: Flow 0.343.0's official linux64 release archive
   (39,606,873 bytes) from the project's GitHub release, kept only if its SHA-256 equals the
   published digest.
2. solution/source/flow-0.343.0/: the source of that build at tag v0.343.0, to read: the files
   solution/source-manifest.txt lists (rust_port/, the library definitions in lib/, tslib/ and
   prelude/, LICENSE, README.md), each kept only if its git blob SHA-1 and size are the listed
   ones, and nothing else. They are taken from the tag's source archive: a copy already on disk
   (--source-tarball) or GitHub's archive of the tag.

Both folders are git-ignored; they enter the uploaded bundle through scripts/package.py.
"""

import argparse
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = (
    "https://github.com/meta/flow/releases/download/v0.343.0/flow-linux64-v0.343.0.zip"
)
SHA256 = "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a"
SIZE = 39606873
DEST = os.path.join(TASK, "solution", "release", "flow-linux64-v0.343.0.zip")
SOURCE_URL = "https://codeload.github.com/facebook/flow/tar.gz/refs/tags/v0.343.0"
SOURCE_TOP = "flow-0.343.0"
SOURCE_MANIFEST = os.path.join(TASK, "solution", "source-manifest.txt")
SOURCE_DEST = os.path.join(TASK, "solution", "source", SOURCE_TOP)


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def blob_sha1(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def read_manifest(path=SOURCE_MANIFEST):
    """{relative path: (blob sha1, size)} from source-manifest.txt."""
    out = {}
    with open(path, encoding="utf-8") as h:
        for line in h:
            if not line.strip() or line.startswith("#"):
                continue
            sha, size, rel = line.rstrip("\n").split(" ", 2)
            out[rel] = (sha, int(size))
    return out


def source_problems(dest=SOURCE_DEST, manifest=None):
    """What differs between a staged source folder and the manifest (empty when it matches)."""
    manifest = manifest if manifest is not None else read_manifest()
    problems = []
    seen = set()
    for dirpath, dirnames, filenames in os.walk(dest):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, dest).replace(os.sep, "/")
            seen.add(rel)
            if os.path.islink(full) or rel not in manifest:
                problems.append(f"not listed: {rel}")
                continue
            with open(full, "rb") as h:
                data = h.read()
            if (blob_sha1(data), len(data)) != manifest[rel]:
                problems.append(f"differs: {rel}")
    problems += [f"missing: {rel}" for rel in sorted(set(manifest) - seen)]
    return problems


def stage_release():
    if os.path.exists(DEST) and digest(DEST) == SHA256:
        print(f"already staged: {DEST}")
        return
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


def stage_source(tarball):
    manifest = read_manifest()
    if os.path.isdir(SOURCE_DEST) and not source_problems(SOURCE_DEST, manifest):
        print(f"already staged: {SOURCE_DEST}")
        return
    work = tempfile.mkdtemp(prefix="flow-source-")
    try:
        if tarball is None:
            tarball = os.path.join(work, "source.tar.gz")
            with (
                urllib.request.urlopen(SOURCE_URL, timeout=300) as r,
                open(tarball, "wb") as out,
            ):
                shutil.copyfileobj(r, out)
        new = os.path.join(work, SOURCE_TOP)
        found = 0
        with tarfile.open(tarball, "r:gz") as tar:
            for m in tar:
                if not m.isfile() or not m.name.startswith(SOURCE_TOP + "/"):
                    continue
                rel = m.name[len(SOURCE_TOP) + 1 :]
                if rel not in manifest:
                    continue
                data = tar.extractfile(m).read()
                if (blob_sha1(data), len(data)) != manifest[rel]:
                    sys.exit(f"{rel} in {tarball} is not the tag's file")
                path = os.path.join(new, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as h:
                    h.write(data)
                found += 1
        wrong = source_problems(new, manifest)
        if wrong:
            sys.exit(
                "the source archive does not hold the listed files: "
                + "; ".join(wrong[:5])
            )
        if os.path.exists(SOURCE_DEST):
            shutil.rmtree(SOURCE_DEST)
        os.makedirs(os.path.dirname(SOURCE_DEST), exist_ok=True)
        shutil.move(new, SOURCE_DEST)
        print(f"staged {found} source files into {SOURCE_DEST}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--source-tarball", help="the tag's source archive, already on disk"
    )
    a = ap.parse_args()
    stage_release()
    stage_source(a.source_tarball)
    return 0


if __name__ == "__main__":
    sys.exit(main())

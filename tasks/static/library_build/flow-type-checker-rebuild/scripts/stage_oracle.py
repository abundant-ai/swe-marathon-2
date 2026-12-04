"""Stage the reference implementation's release archive and its source into solution/.

usage: python3 -I scripts/stage_oracle.py [--source-tarball PATH]

1. solution/release/flow-linux64-v0.343.0.zip: Flow 0.343.0's official linux64 release archive
   (39,606,873 bytes) from the project's GitHub release, kept only if its SHA-256 equals the
   published digest.
2. solution/source/flow-0.343.0/: the source of that build at tag v0.343.0, to read: the files
   solution/source-manifest.txt lists (rust_port/, the library definitions in lib/, tslib/ and
   prelude/, LICENSE, README.md), each kept only if its git blob SHA-1 and size are the listed
   ones, and nothing else. They are taken from the tag's source archive: a copy already on disk
   (--source-tarball) or GitHub's archive of the tag. Fourteen listed files are made from the
   tag's (derive()): the 13 TypeScript declarations with Flow's changes in place
   (tslib_patched/<name>.d.ts: tslib/<name>.d.ts with the tag's tslib_patches/<name>.diff
   applied hunk by hunk, as the tag's apply_patch() applies it), and flowlib_contents.rs with
   its macro reading them (LOADER_EDITS). The diffs themselves are not listed.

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


FLOWLIB_SRC = "rust_port/crates/flow_flowlib/src"
# The tag's tslib_patches/<name>.diff blobs: git blob SHA-1 and size.
TSLIB_PATCHES = {
    "lib.es2015.collection": ("fb7d3a1a94d1ab4adb55b8b497cfd497dab306e0", 3185),
    "lib.es2015.core": ("5e143c6e132295e09ef70606ca0796b07fe5c500", 6988),
    "lib.es2015.iterable": ("ab69f09eed1e239bfdcf3977da1cf381a39710aa", 1575),
    "lib.es2015.promise": ("55f6f13720601a2193a6cc69e7e06a0f948af7e4", 2717),
    "lib.es2016.array.include": ("5ec1c6e0bb5d098c1efd98690c958243d391e413", 873),
    "lib.es2017.object": ("e2c061ed750310ec21e68277f8bf0d9f17703892", 642),
    "lib.es2019.array": ("e6c04b1713eed597234df5d40c23f9ff01cf0ca6", 816),
    "lib.es2019.object": ("1bb3031750d1292360ee4009de8682346cc9a10b", 724),
    "lib.es2020.promise": ("399b0692cad423d821e1f91fba95cabcf4c99260", 1274),
    "lib.es2024.object": ("66acb48be5e116740b705fb3fb889a72c11b5878", 321),
    "lib.esnext.collection": ("5a64df928c02a8d9eb41014420b5198379633dc1", 3396),
    "lib.esnext.iterator": ("4c126389e99f360cb585596fbeb8f069958f18ae", 1803),
    "react-dom": ("7029a59719b7346dac8bbc23eb7e19561f585aaa", 8641),
}
LOADER = FLOWLIB_SRC + "/flowlib_contents.rs"
LOADER_TAG = ("a81c862d72ee39695dc72571b7ceddb0d3736951", 14205)
LOADER_EDITS = [
    (
        """/// A library from `tslib/` with the Flow-specific changes in `tslib_patches/<name>.diff` applied.
macro_rules! tslib_patched_file {
    ($vis:vis $name:ident, $filename:literal) => {
        $vis static $name: LazyLock<String> = LazyLock::new(|| {
            apply_patch(
                tslib_contents::$name,
                include_str!(concat!("tslib_patches/", $filename, ".diff")),
            )
            .unwrap_or_else(|| {
                panic!(concat!(
                    "tslib_patches/",
                    $filename,
                    ".diff should apply to tslib/",
                    $filename,
                    ".d.ts"
                ))
            })
        });
    };
}
""",
        """/// A library from `tslib/` with the Flow-specific changes applied: `tslib_patched/<name>.d.ts` is
/// `tslib/<name>.d.ts` with Flow's changes in place (the tag's `tslib_patches/<name>.diff`, applied
/// hunk by hunk as `apply_patch` applies it).
macro_rules! tslib_patched_file {
    ($vis:vis $name:ident, $filename:literal) => {
        $vis static $name: LazyLock<String> = LazyLock::new(|| {
            String::from(include_str!(concat!("tslib_patched/", $filename, ".d.ts")))
        });
    };
}
""",
    ),
    (
        """/// Applies a unified diff to the text it was made from. Every hunk must match exactly at the lines
/// it names, so a diff made against another version of the text fails instead of applying loosely.
fn apply_patch(""",
        """/// Applies a unified diff to the text it was made from. Every hunk must match exactly at the lines
/// it names, so a diff made against another version of the text fails instead of applying loosely.
#[cfg(test)]
fn apply_patch(""",
    ),
    (
        """/// Parses the old-file range of a hunk header, `@@ -start[,len] +start[,len] @@`.
fn parse_hunk_header(""",
        """/// Parses the old-file range of a hunk header, `@@ -start[,len] +start[,len] @@`.
#[cfg(test)]
fn parse_hunk_header(""",
    ),
]


def patched_path(name):
    return f"{FLOWLIB_SRC}/tslib_patched/{name}.d.ts"


def diff_path(name):
    return f"{FLOWLIB_SRC}/tslib_patches/{name}.diff"


def apply_patch(original, diff):
    """The tag's apply_patch() (flowlib_contents.rs) in Python: every hunk must match exactly at
    the lines it names. None when it does not apply."""
    orig = original.splitlines(keepends=True)
    lines = diff.splitlines(keepends=True)
    out, nxt, k = [], 0, 0
    while k < len(lines) and not lines[k].startswith("@@"):
        k += 1
    while k < len(lines):
        old = lines[k][len("@@ -") :].split(" ")[0]
        k += 1
        first, _, count = old.partition(",")
        first, count = int(first), int(count) if count else 1
        start = first if count == 0 else first - 1
        if start < nxt:
            return None
        out.extend(orig[nxt:start])
        nxt = start
        while k < len(lines) and not lines[k].startswith("@@"):
            tag, text = lines[k][:1], lines[k][1:]
            k += 1
            if tag in (" ", "-"):
                if nxt >= len(orig) or orig[nxt] != text:
                    return None
                if tag == " ":
                    out.append(text)
                nxt += 1
            elif tag == "+":
                out.append(text)
            else:
                return None
    out.extend(orig[nxt:])
    return "".join(out)


def derived_paths():
    return {patched_path(n) for n in TSLIB_PATCHES} | {LOADER}


def derive(tag):
    """The 14 listed files made from the tag's files `tag` ({path: bytes}, which must hold the 13
    diffs, their tslib/ declarations and the tag's flowlib_contents.rs)."""
    out = {}
    for name, want in TSLIB_PATCHES.items():
        diff = tag[diff_path(name)]
        if (blob_sha1(diff), len(diff)) != want:
            sys.exit(f"{diff_path(name)} is not the tag's file")
        original = tag[f"tslib/{name}.d.ts"].decode("utf-8")
        patched = apply_patch(original, diff.decode("utf-8"))
        if patched is None or patched == original:
            sys.exit(f"{diff_path(name)} does not apply to tslib/{name}.d.ts")
        out[patched_path(name)] = patched.encode("utf-8")
    loader = tag[LOADER]
    if (blob_sha1(loader), len(loader)) != LOADER_TAG:
        sys.exit(f"{LOADER} is not the tag's file")
    text = loader.decode("utf-8")
    for old, new in LOADER_EDITS:
        if text.count(old) != 1:
            sys.exit(f"{LOADER}: an edit does not apply")
        text = text.replace(old, new)
    out[LOADER] = text.encode("utf-8")
    return out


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
        derived = derived_paths()
        inputs = {diff_path(n) for n in TSLIB_PATCHES} | {LOADER}
        inputs |= {f"tslib/{n}.d.ts" for n in TSLIB_PATCHES}
        tag = {}
        found = 0

        def put(rel, data):
            path = os.path.join(new, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as h:
                h.write(data)

        with tarfile.open(tarball, "r:gz") as tar:
            for m in tar:
                if not m.isfile() or not m.name.startswith(SOURCE_TOP + "/"):
                    continue
                rel = m.name[len(SOURCE_TOP) + 1 :]
                if rel not in manifest and rel not in inputs:
                    continue
                data = tar.extractfile(m).read()
                if rel in inputs:
                    tag[rel] = data
                if rel not in manifest or rel in derived:
                    continue
                if (blob_sha1(data), len(data)) != manifest[rel]:
                    sys.exit(f"{rel} in {tarball} is not the tag's file")
                put(rel, data)
                found += 1
        missing = inputs - set(tag)
        if missing:
            sys.exit(f"{tarball} lacks {sorted(missing)[:3]}")
        for rel, data in derive(tag).items():
            put(rel, data)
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

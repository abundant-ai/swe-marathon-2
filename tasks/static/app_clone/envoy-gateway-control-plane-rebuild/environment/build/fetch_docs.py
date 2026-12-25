"""Fetches the reference documentation at pinned commits and checks it before it is installed.

Each set is checked by a list digest: sha256 over the sorted lines "<path>\\t<bytes>\\t<git blob
sha1>\\n" of the files in the set, as the commit's tree lists them. Files reach the working copy
through git, which checks every object against its hash.

    python3 fetch_docs.py OUT_DIR
"""

import hashlib
import os
import shutil
import subprocess
import sys
import time

EG_REPO = "https://github.com/envoyproxy/gateway"
EG_COMMIT = "02e9f89d1c1dc16b723de48fa3289dfa413a6e01"
GWAPI_REPO = "https://github.com/kubernetes-sigs/gateway-api"
GWAPI_COMMIT = "8bb74df00e56ec8f944d48c25e6c1c9c2f6848e3"
NOTES = ["v1.9.0", "v1.9.1", "v1.9.2", "v1.9.3", "v1.10.0"]

SETS = [
    (
        EG_REPO,
        EG_COMMIT,
        "eg-docs",
        140,
        1913755,
        "a73750251f03ba30c11a70b5132db4eec22b378796787f94c0f57fe88fe3a4f3",
        lambda p: p.startswith("site/content/en/v1.10/") and p.endswith(".md"),
    ),
    (
        EG_REPO,
        EG_COMMIT,
        "eg-notes",
        5,
        113162,
        "1b335807a61bbc2bd88c90420c6e5c314005fddc2abf5bfcfba85af8df4b4214",
        lambda p: p in [f"site/content/en/news/releases/notes/{n}.md" for n in NOTES],
    ),
    (
        GWAPI_REPO,
        GWAPI_COMMIT,
        "gwapi-site",
        74,
        431803,
        "d93b8cb7ea6afda8fdc210d0a3a09ca2adf00f69250c034ebb5bc08ac9305d85",
        lambda p: p.startswith("site/content/en/") and p.endswith(".md"),
    ),
    (
        GWAPI_REPO,
        GWAPI_COMMIT,
        "gwapi-geps",
        60,
        1152354,
        "bb183a7274115a8090dbfb2cb7d30ab2333175d972424a7d4516bcc23a8da07b",
        lambda p: p.startswith("geps/") and p.endswith(".md"),
    ),
]

# Pages that document a command-line tool this setup does not include.
DROP = [
    "site/content/en/v1.10/tasks/operations/egctl.md",
    "site/content/en/v1.10/install/install-egctl.md",
]


def git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")


def checkout(repo, commit, dest):
    if os.path.isdir(os.path.join(dest, ".git")):
        return
    os.makedirs(dest)
    git(dest, "init", "-q")
    git(dest, "remote", "add", "origin", repo)
    for attempt in range(1, 6):
        try:
            git(dest, "fetch", "-q", "--depth", "1", "origin", commit)
            break
        except subprocess.CalledProcessError:
            if attempt == 5:
                raise
            time.sleep(15 * attempt)
    git(dest, "checkout", "-q", commit)
    if git(dest, "rev-parse", "HEAD").strip() != commit:
        raise SystemExit(f"unexpected commit in {repo}")


def tree_rows(dest):
    rows = []
    for line in git(dest, "ls-tree", "-r", "-l", "HEAD").splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, sha, size = meta.split()
        if kind == "blob":
            rows.append((path, int(size), sha))
    return rows


def main():
    out = sys.argv[1]
    work = "/tmp/docs-src"
    for repo, commit, label, count, total, digest, pick in SETS:
        dest = os.path.join(work, repo.rsplit("/", 1)[1])
        checkout(repo, commit, dest)
        rows = sorted(r for r in tree_rows(dest) if pick(r[0]))
        data = "".join(f"{p}\t{b}\t{s}\n" for p, b, s in rows).encode("utf-8")
        got = hashlib.sha256(data).hexdigest()
        if got != digest or len(rows) != count or sum(r[1] for r in rows) != total:
            raise SystemExit(
                f"{label}: list digest {got}, {len(rows)} files, "
                f"{sum(r[1] for r in rows)} bytes do not match the pin"
            )
        if git(dest, "status", "--porcelain").strip():
            raise SystemExit(f"{label}: the working copy differs from the commit")
        for path, _, _ in rows:
            if path in DROP:
                continue
            if label == "eg-docs":
                rel = os.path.join(
                    "envoy-gateway", path[len("site/content/en/v1.10/") :]
                )
            elif label == "eg-notes":
                rel = os.path.join(
                    "envoy-gateway", "release-notes", os.path.basename(path)
                )
            elif label == "gwapi-site":
                rel = os.path.join("gateway-api", path[len("site/content/en/") :])
            else:
                rel = os.path.join("gateway-api", path)
            dst = os.path.join(out, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(dest, path), dst)
        print(f"{label}: {len(rows)} files checked")
    shutil.rmtree(work)


if __name__ == "__main__":
    main()

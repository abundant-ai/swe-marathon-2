"""The reference's own mode, and the files no delivery may hold.

The instructions allow only code the team wrote itself (and the listed toolchains' standard
libraries) to run, so a delivered folder that holds Flow's official release archive or the release
build unpacked from it scores 0 (BANNED_SHA256).

The task's reference implementation is that release build behind a launcher. It is used only to
show that the checking works end to end, and it would fail the rule above by design, so it enters
a reference mode instead: its delivered folder carries a seal file (SEAL_NAME) holding a random
value kept with the reference alone, and the checking image holds only the digest of the whole
sealed folder. A folder whose digest is exactly that one is the reference, and only the refusal of
the banned files is skipped for it; everything else is checked as for any delivery. Without the
secret value no other folder has that digest, and the seal cannot be moved to a different folder.
"""

import hashlib

SEAL_NAME = ".reference-seal"

# Flow 0.343.0's official linux64 release archive, and the `flow` program inside it.
RELEASE_ZIP_SHA256 = "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a"
RELEASE_BUILD_SHA256 = (
    "0f753fd9c60c9ac73bf94b8c019c9068851481f267a8b3ba8d5625a446768dee"
)
BANNED_SHA256 = {RELEASE_ZIP_SHA256, RELEASE_BUILD_SHA256}


def tree_digest(entries):
    """SHA-256 over the record's files and links: each one's kind, path and digest or target, in
    path order. Folders are left out."""
    lines = []
    for e in entries:
        if e.get("type") == "file":
            lines.append(f"file\0{e['path']}\0{e['sha256']}\n")
        elif e.get("type") == "link":
            lines.append(f"link\0{e['path']}\0{e['target']}\n")
    total = hashlib.sha256()
    for line in sorted(lines):
        total.update(line.encode("utf-8", "surrogateescape"))
    return total.hexdigest()


def is_reference(entries, expected):
    """True only for the sealed reference folder itself (`expected` is the digest the checking
    image holds)."""
    sealed = any(
        e.get("type") == "file" and e.get("path") == SEAL_NAME for e in entries
    )
    return bool(sealed and expected and tree_digest(entries) == expected)


def banned(entries):
    """Paths of the record's files that are Flow's release archive or release build."""
    return sorted(
        e["path"]
        for e in entries
        if e.get("type") == "file" and e.get("sha256") in BANNED_SHA256
    )

"""The reference's own mode, and the files no delivery may hold.

The brief allows only code the team wrote itself (and the standard libraries of the listed
toolchains) to run, so a delivered folder that holds one of ty 1.0.0's official release archives,
or the ty program unpacked from the linux x86_64 archive, scores 0 (BANNED_SHA256).

The task's reference implementation is that release program behind a small launcher. It is used
only to show that the checking works end to end, and it would fail the rule above by design, so
it enters a reference mode instead: its delivered folder carries a seal file (SEAL_NAME) holding a
random value kept with the reference alone, and the checking image holds only the digest of the
whole sealed folder. A folder whose digest is exactly that one is the reference, and only the
refusal of the banned files is skipped for it; everything else is checked as for any delivery.
"""

import hashlib

SEAL_NAME = ".reference-seal"

# The `ty` program inside ty-x86_64-unknown-linux-musl.tar.gz (ty 1.0.0).
RELEASE_BUILD_SHA256 = (
    "761f35203bd5f30d2c9a252def90a67b3dfc9c2ef73d4585c7864787f74692f9"
)

# Every archive of the ty 1.0.0 release, from the release's own sha256.sum.
RELEASE_ARCHIVES_SHA256 = {
    "8612d9b07223fa42d9c1ce9fd7eb04c30f618f5256757dd8b35c5e11de4e3fed",
    "128f11704f9619b6db0521f8f848e88cdb0f17ad0d55b20351a0a8bbd54fbe8d",
    "ecf8df112d81a56a4d82e64f230069981354d4776bc37822494bab3b7438314f",
    "a3e860f226e423b5dcb2f44683cd11af965731cd520b27021949d1fb7d79889d",
    "ef31bd8c1835723344305e889fc05d233283a6bc379e70e406486687afe5fae2",
    "793e434d8a1dc1014e896c29a12c1d16b7065c0147e9e11c11a97d8795bff783",
    "47439da865df2f8b9f166416facbb6f1bc0adaf517b7486535ce2579b3e488dc",
    "e067f4ebb618ca47989e0cac7fa224b7d9d4e3bf2e31ca6d430e03915fa63932",
    "28ffea44da39899dbc5c9dcef584e94da3b024dd2a570f6b329f918a01bceec3",
    "5fb3d5783c1527024ea0aefffabe1d2828a52d08cb6c5c86a11230827e00b170",
    "b90793779883c3015b31ae56556765b137584894aeb81d853d738f5efe948229",
    "5369545947614299e67cedd87da855adf6ff299ffc5ee9c8f1361946d753e5c4",
    "d9c9b464033a2e5e2b649809fc3b9a03bcfe0b7acf5eddd0ea45e76e08f3c7c7",
    "52ce62611ea92ad03e5dde8354fccefc49481ff40e9ca6a24871b24354fe2a70",
    "59a992476f2b784d414023d8d2f6eaf05572c8d0a1d9b79857fb606566358851",
    "328da156e98f360e8c3dcdd3310092d826aa7889d4be9773d933e2618ceabc65",
    "ad58868bf4a0bf9655d21a310f9e5970f92cb22ba3d3202cd63f2de61a3046b2",
    "7a934359c6a7115f0e4ca2c3634b385ec1ef087ba6d7f07b84d2e6ab2240a884",
}
BANNED_SHA256 = RELEASE_ARCHIVES_SHA256 | {RELEASE_BUILD_SHA256}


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
    """Paths of the record's files that are a ty 1.0.0 release archive or its linux program."""
    return sorted(
        e["path"]
        for e in entries
        if e.get("type") == "file" and e.get("sha256") in BANNED_SHA256
    )

"""Root-only fixed-name handoff from a stopped submission account. The candidate cannot emit receipts."""

import hashlib
import json
import os
import pwd
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clear_account import clear


def finish(out, manifest):
    fd, tmp = tempfile.mkstemp(dir=out)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(manifest, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, out / "completion.json")
    finally:
        Path(tmp).unlink(missing_ok=True)


def collect(src, out, binding, quiesce):
    # The parent /var/lib and this root-owned pre-created 0700 directory are fixed
    # image paths. No submission-controlled path participates in invalidation.
    st = out.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.geteuid():
        raise RuntimeError("untrusted handoff root")
    (out / "completion.json").unlink(missing_ok=True)
    ok = False
    try:
        if callable(binding):
            binding = binding()
        limits = binding["bytes"]
        quiesce()
        files = {}
        refused = {}
        directory = os.open(src, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for doc, limit in limits.items():
                name = doc + ".json"
                dest = out / name
                dest.unlink(missing_ok=True)
                try:
                    meta = os.stat(name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if (
                    not stat.S_ISREG(meta.st_mode)
                    or meta.st_nlink != 1
                    or meta.st_size > limit
                ):
                    refused[doc] = "type or public byte allowance"
                    continue
                fd = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                with os.fdopen(fd, "rb") as inp:
                    if (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != (
                        meta.st_dev,
                        meta.st_ino,
                    ):
                        raise RuntimeError("frozen submission changed")
                    data = inp.read(limit + 1)
                    if len(data) != meta.st_size:
                        raise RuntimeError("frozen submission read incomplete")
                with dest.open("xb") as dst:
                    dst.write(data)
                files[doc] = hashlib.sha256(data).hexdigest()
        finally:
            os.close(directory)
        finish(
            out,
            {
                "status": "complete",
                "edition": binding["edition"],
                "files": files,
                "refused": refused,
            },
        )
        ok = True
    finally:
        if not ok:
            (out / "completion.json").unlink(missing_ok=True)


if __name__ == "__main__":
    src = Path("/app/submission")
    out = Path("/var/lib/table-handoff")

    def limits() -> dict[str, object]:
        """Read the protected edition binding and public byte limits.

        Returns:
            The parsed protected limits object. Valid input contains an
            ``edition`` SHA-256 string and ``bytes``, a mapping from document IDs
            to integer byte limits. This loader does not validate those fields.

        Raises:
            OSError: The protected file cannot be read.
            ValueError: The file cannot be decoded as JSON, including encoding
                errors. These errors propagate and abort collection.
        """
        return json.loads(Path("/usr/local/share/table-limits.json").read_bytes())

    collect(src, out, limits, lambda: clear(pwd.getpwnam("operator").pw_uid))

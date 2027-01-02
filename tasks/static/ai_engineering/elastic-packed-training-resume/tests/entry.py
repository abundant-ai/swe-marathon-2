"""Bind the result directory and clear old judgments before importing any native dependencies."""

import os
import sys
from pathlib import Path

FILES = ("score_raw.json", "metrics.json", "reward.txt")
ROOT = Path(__file__).resolve().parent


def invalidate(fd: int) -> None:
    """Remove only the named result and staging files through a bound directory."""
    for name in FILES:
        for item in (name, name + ".tmp"):
            try:
                os.unlink(item, dir_fd=fd)
            except FileNotFoundError:
                pass


def main() -> None:
    """Hold the trusted directory through package imports, grading and publication."""
    anchor = os.open("/logs", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    fd = None
    trusted = False
    complete = False
    try:
        meta = os.fstat(anchor)
        if meta.st_uid or meta.st_mode & 0o022:
            raise RuntimeError("untrusted log parent")
        fd = os.open(
            "verifier", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=anchor
        )
        meta = os.fstat(fd)
        if meta.st_uid or meta.st_mode & 0o022:
            raise RuntimeError("untrusted score directory")
        trusted = True
        invalidate(fd)
        sys.path.insert(0, str(ROOT))
        import verify

        raw, metrics = verify.evaluate_all()
        verify.publish(fd, raw, metrics)
        complete = True
    finally:
        try:
            if trusted and not complete:
                invalidate(fd)
        finally:
            if fd is not None:
                os.close(fd)
            os.close(anchor)


if __name__ == "__main__":
    main()

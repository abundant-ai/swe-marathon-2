#!/usr/bin/env python3
"""Safe file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular file inside /cua/sub and /cua/ref without following symlinks, compares them
(normalizing .tscn random IDs), and prints both sides for the CUA judge.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, "/tests")
from verifier.compare import compare_text, normalize_tscn

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
MAX_BYTES = 128 * 1024


def _read_safe(root: Path, rel: str) -> tuple[str | None, str | None]:
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None, "invalid path"
    parts = Path(rel).parts
    if not parts:
        return None, "invalid path"
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        if st.st_size > MAX_BYTES:
            return None, "file too large"
        chunks: list[bytes] = []
        total = 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            total += len(b)
            if total > MAX_BYTES:
                return None, "file too large"
            chunks.append(b)
        return b"".join(chunks).decode("utf-8", errors="replace"), None
    except OSError as e:
        if e.errno == 40:  # ELOOP (symlink)
            return None, "refused: symlink"
        return None, f"cannot open: {e.strerror}"
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    rel = sys.argv[1]
    sub_txt, sub_err = _read_safe(SUB_ROOT, rel)
    ref_txt, ref_err = _read_safe(REF_ROOT, rel)
    print(f"FILE: {rel}")
    if ref_err is not None:
        print(f"REF_ERROR: {ref_err}")
    if sub_err is not None:
        print(f"SUB_ERROR: {sub_err}")
    if sub_txt is not None and ref_txt is not None:
        is_tscn = rel.endswith((".tscn", ".tres"))
        same = compare_text(ref_txt, sub_txt, tscn=is_tscn)
        print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
        print("--- REFERENCE ---")
        print((normalize_tscn(ref_txt) if is_tscn else ref_txt)[:1600])
        print("--- SUBMISSION ---")
        print((normalize_tscn(sub_txt) if is_tscn else sub_txt)[:1600])
    elif ref_txt is not None:
        print("--- REFERENCE ---")
        print(ref_txt[:1600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

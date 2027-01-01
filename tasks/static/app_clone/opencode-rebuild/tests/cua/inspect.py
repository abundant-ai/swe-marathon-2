#!/usr/bin/python3 -I
"""Safe file and TUI exit-status inspection tool for opencode-rebuild CUA evidence.

Usage:
  /cua/bin/inspect <rel_path>  Compare regular file under /cua/ref and /cua/sub
                               preserving exact leading indentation/bytes.
  /cua/bin/inspect _tui_exit   Compare trusted supervisor exit status for both TUIs.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
STATUS_ROOT = Path("/cua/status")
MAX_BYTES = 128 * 1024


def _read_safe(root: Path, rel: str) -> tuple[str | None, str, str | None]:
    """Read a regular file beneath root, returning (content, status, error).

    status is one of:
      - "PRESENT": readable regular file within MAX_BYTES
      - "ABSENT": ENOENT at target (file genuinely does not exist)
      - "ERROR": entry exists or cannot be read safely (oversized, symlink, dir, EACCES, etc.)
    """
    import errno

    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None, "ERROR", "invalid path"
    parts = Path(rel).parts
    if not parts:
        return None, "ERROR", "invalid path"
    dir_fd = -1
    fd = -1
    try:
        try:
            dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            for part in parts[:-1]:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = nxt
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, "ERROR", "refused: symlink"
            return None, "ERROR", f"workspace parent error: {exc.strerror}"
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "ERROR", "not a regular file"
        if st.st_size > MAX_BYTES:
            return None, "ERROR", f"file too large ({st.st_size} bytes)"
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > MAX_BYTES:
                return None, "ERROR", "file too large"
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8", errors="replace"), "PRESENT", None
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return None, "ABSENT", f"cannot open: {exc.strerror}"
        if exc.errno == errno.ELOOP:
            return None, "ERROR", "refused: symlink"
        return None, "ERROR", f"cannot open: {exc.strerror}"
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


def _mask_roots_only(text: str, *, work_dir: str, home_dir: str) -> str:
    """Replace only side-specific root paths while preserving exact indentation and newlines."""
    return text.replace(work_dir, "/WORK").replace(home_dir, "/HOME")


def _inspect_tui_exit() -> int:
    import time

    ref_path = STATUS_ROOT / "ref_tui.exit"
    sub_path = STATUS_ROOT / "sub_tui.exit"
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline and not (ref_path.is_file() and sub_path.is_file()):
        time.sleep(0.15)
    ref_val = ref_path.read_text(encoding="utf-8").strip() if ref_path.is_file() else "RUNNING_OR_MISSING"
    sub_val = sub_path.read_text(encoding="utf-8").strip() if sub_path.is_file() else "RUNNING_OR_MISSING"
    # Clean exit is code 0 or graceful SIGINT (130 / SIGNAL=2); crashes (SIGABRT/SIGSEGV/etc.) fail.
    clean_vals = {"EXIT=0", "SIGNAL=2", "EXIT=130"}
    ref_clean = ref_val in clean_vals
    sub_clean = sub_val in clean_vals
    same = ref_clean and sub_clean
    print("FILE: _tui_exit")
    print(f"REF_EXIT: {ref_val} ({'CLEAN' if ref_clean else 'ABNORMAL'})")
    print(f"SUB_EXIT: {sub_val} ({'CLEAN' if sub_clean else 'ABNORMAL'})")
    print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
    return 0


def main() -> int:
    """Compare /cua/ref/<rel> and /cua/sub/<rel> safely for CUA judge inspection."""
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path|_tui_exit>")
        return 2
    rel = sys.argv[1]
    if rel == "_tui_exit":
        return _inspect_tui_exit()

    sub_txt, sub_status, sub_err = _read_safe(SUB_ROOT, rel)
    ref_txt, ref_status, ref_err = _read_safe(REF_ROOT, rel)
    print(f"FILE: {rel}")
    print(f"REF_STATUS: {ref_status if ref_err is None else f'{ref_status} ({ref_err})'}")
    print(f"SUB_STATUS: {sub_status if sub_err is None else f'{sub_status} ({sub_err})'}")

    if ref_status == "ABSENT" and sub_status == "ABSENT":
        print("MATCH: BOTH_ABSENT")
        return 0
    if ref_status != "PRESENT" or sub_status != "PRESENT":
        print("MATCH: DIFFERENT")
        if ref_txt is not None:
            print("--- REFERENCE ---")
            print(_mask_roots_only(ref_txt, work_dir="/cua/ref", home_dir="/cua/home-ref")[:1600])
        if sub_txt is not None:
            print("--- SUBMISSION ---")
            print(_mask_roots_only(sub_txt, work_dir="/cua/sub", home_dir="/cua/home-sub")[:1600])
        return 0

    norm_ref = _mask_roots_only(ref_txt, work_dir="/cua/ref", home_dir="/cua/home-ref")
    norm_sub = _mask_roots_only(sub_txt, work_dir="/cua/sub", home_dir="/cua/home-sub")
    print(f"MATCH: {'SAME' if norm_ref == norm_sub else 'DIFFERENT'}")
    print("--- REFERENCE ---")
    print(norm_ref[:1600])
    print("--- SUBMISSION ---")
    print(norm_sub[:1600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

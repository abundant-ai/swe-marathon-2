#!/usr/bin/env python3
"""Between CUA sessions (root; cua-verify runs it before every session and every rerun).

    cua_reset.py UX_DIR            stop both programs, account for the session that just ended,
                                   give the next one fresh folders
    cua_reset.py UX_DIR --final    the same after the last session, without new folders

Every session starts from the folders cua_stage.sh made: the models alone in /cua/sub and
/cua/ref, and empty homes. No file of an earlier session can stand in for one this session's
commands should write.

Exit 1 (cua-verify then reports an infrastructure error, never a score) when the broker could not
start the submission's display (UX_DIR/infra_error.txt). The instruction allows each start of a
program 1 GiB of files; a session whose files exceed that times the number of starts the broker
counted in it (UX_DIR/starts.txt) is recorded in UX_DIR/over_limit.txt, and cua_stage.sh then voids
the stage. Standard library only."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SUB_UID, OBS_UID = 10001, 10002
MODELS = Path("/cua/models")
MAX_START_BYTES = 1024 * 2**20   # all files one start of a program may write (instruction)


def stop_programs() -> None:
    """Ends the cgx and ccx instances a session left running (both programs, and anything else
    the explorer's shell started), and resets the nested Xephyr :2 server so keyboard, pointer
    and display state do not carry across sessions."""
    for args in (["-KILL", "-u", str(SUB_UID)], ["-KILL", "-u", str(OBS_UID)],
                 ["-KILL", "-f", "/cua/gold/bin/"], ["-f", "xterm -geometry"],
                 ["-KILL", "-f", "Xephyr :2"]):
        subprocess.run(["pkill", *args], capture_output=True, check=False)
    for p in ("/tmp/.X11-unix/X2", "/tmp/.X2-lock"):
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass
    time.sleep(1)


def submission_bytes() -> int:
    """Bytes in regular files the submission's user owns under /cua (links not followed)."""
    total = 0
    for dirpath, _dirs, files in os.walk("/cua", followlinks=False):
        for n in files:
            try:
                st = os.lstat(os.path.join(dirpath, n))
            except OSError:
                continue
            if st.st_uid == SUB_UID and (st.st_mode & 0o170000) == 0o100000:
                total += st.st_size
    return total


def take_starts(ux: Path) -> int:
    """Starts of the submission's programs since the last reset (the broker's count), cleared."""
    p = ux / "starts.txt"
    try:
        n = len(p.read_text(errors="replace").splitlines())
        p.unlink()
    except OSError:
        n = 0
    return n


def reset_folders() -> None:
    for d, owner, mode in (("/cua/sub", OBS_UID, 0o1777), ("/cua/ref", OBS_UID, 0o700),
                           ("/cua/home-sub", SUB_UID, 0o700), ("/cua/home-ref", OBS_UID, 0o700),
                           ("/cua/home-obs", OBS_UID, 0o700)):
        p = Path(d)
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.exists():
            shutil.rmtree(p)
        p.mkdir()
        if d in ("/cua/sub", "/cua/ref"):
            for m in sorted(MODELS.iterdir()):
                if m.is_file() and not m.is_symlink():
                    shutil.copy(m, p / m.name)
                    os.chown(p / m.name, OBS_UID, OBS_UID)
                    os.chmod(p / m.name, 0o644)
        os.chown(p, owner, owner)
        os.chmod(p, mode)


def main() -> int:
    ux = Path(sys.argv[1])
    stop_programs()
    written, starts = submission_bytes(), take_starts(ux)
    if written > MAX_START_BYTES * max(1, starts):
        with open(ux / "over_limit.txt", "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} the submission wrote {written} bytes of files in a "
                    f"session of {starts} program starts (limit {MAX_START_BYTES} per start)\n")
    infra = ux / "infra_error.txt"
    if infra.is_file() and infra.read_text(errors="replace").strip():
        print("grader infrastructure failure: " + infra.read_text(errors="replace").strip().splitlines()[-1],
              file=sys.stderr)
        return 1
    if "--final" not in sys.argv[2:]:
        reset_folders()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

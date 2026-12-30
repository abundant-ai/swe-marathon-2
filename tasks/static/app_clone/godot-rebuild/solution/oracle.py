"""Full behavioral verifier oracle for godot-rebuild (Godot 4.8-stable).

Because Godot 4.8-stable is a ~1.37M-LoC 2D/3D engine and interactive editor, the full oracle
intentionally compiles upstream Godot 4.8-stable from source (authenticated via `.reference-key`
against `tests/verifier/reference.sha256`) solely to validate the 567-case live A/B differential
grader and 10-session CUA editor rubric end-to-end.

For an unexempted clean-room positive control (no `.reference-key`), see `solve_partial.sh` and
`cleanroom_godot.c` in this directory; if the upstream tarball is not staged (e.g. a bare checkout),
`oracle()` falls back cleanly to `solve_partial.sh`.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    app: Path
    solution_dir: Path


COMPILE_SH = """#!/usr/bin/env bash
set -euo pipefail
JOBS=$(nproc 2>/dev/null || echo 8)
[ "$JOBS" -gt 8 ] && JOBS=8
if [ ! -d src/godot ]; then
  mkdir -p src
  tar xzf godot-4.8-stable.tar.gz -C src
  mv src/godot-4.8-stable src/godot
fi
cd src/godot
scons -j"$JOBS" platform=linuxbsd target=editor \\
  opengl3=yes vulkan=yes rendering_device=yes \\
  x11=yes wayland=no use_sowrap=no \\
  alsa=no pulseaudio=no dbus=no speechd=no udev=no accesskit=no \\
  disable_xr=yes module_openxr_enabled=no module_mobile_vr_enabled=no \\
  module_visionos_xr_enabled=no module_webxr_enabled=no \\
  module_mono_enabled=no module_webrtc_enabled=no \\
  linker=lld lto=none debug_symbols=no warnings=no optimize=speed
mkdir -p ../../bin
bin=$(ls -1 bin/godot.linuxbsd.editor.* | head -1)
install -m 0755 "$bin" ../../bin/godot
strip ../../bin/godot
"""


def oracle(context: OracleContext) -> None:
    """Populate /app/rebuild with the full behavioral oracle, or fall back to solve_partial.sh."""
    tarball = context.solution_dir / "godot-4.8-stable.tar.gz"
    ref_key = context.solution_dir / ".reference-key"
    if not tarball.is_file() or not ref_key.is_file():
        partial = context.solution_dir / "solve_partial.sh"
        if partial.is_file():
            subprocess.run(["bash", str(partial), str(context.app)], check=True)
            return
        raise FileNotFoundError(f"missing oracle inputs in {context.solution_dir}")

    context.app.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tarball, context.app / "godot-4.8-stable.tar.gz")
    shutil.copy2(ref_key, context.app / ".reference-key")
    compile_path = context.app / "compile.sh"
    compile_path.write_text(COMPILE_SH)
    compile_path.chmod(0o755)

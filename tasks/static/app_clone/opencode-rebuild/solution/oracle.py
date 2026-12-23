"""Oracle solution for opencode-rebuild: stages OpenCode 2.6.6 source + source-delivered Web UI + offline compile.sh."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    """Paths provided to oracle() by solve.sh."""

    app: Path
    solution_dir: Path


COMPILE_SH = """#!/usr/bin/env bash
set -euo pipefail
ARCH=$(uname -m)
if [ "$ARCH" != "x86_64" ] && [ "$ARCH" != "amd64" ]; then
  echo "opencode-rebuild reference build targets linux/amd64 (found $ARCH)" >&2
  exit 1
fi
if [ ! -d src/opencode ]; then
  mkdir -p src/opencode
  tar -xJf opencode-src.tar.xz -C src/opencode
  cat opencode-deps.tar.xz.* | tar -xJf - -C src/opencode
fi
cd src/opencode
WEB_ARGS="--skip-web-ui"
if [ -d ../../web-ui ]; then
  rm -rf web-dist
  mkdir -p web-dist
  cp ../../web-ui/index.html ../../web-ui/style.css web-dist/
  bun build ../../web-ui/boot.ts ../../web-ui/app.ts --target=browser --outdir=web-dist --format=esm
  sed -i 's/, "app_bg.wasm"//' packages/cli/script/app-assets.ts
  export OPENCODE_WEB_DIR="$PWD/web-dist"
  WEB_ARGS=""
fi
OPENCODE_CHANNEL=latest OPENCODE_VERSION=2.6.6 \\
  bun run --cwd packages/cli script/build.ts --single --skip-install --skip-ripgrep $WEB_ARGS
mkdir -p ../../bin
BIN=$(find packages/cli/dist -type f -name opencode | head -n 1)
install -m 0755 "$BIN" ../../bin/opencode
"""


def oracle(context: OracleContext) -> None:
    """Populate /app/rebuild with OpenCode 2.6.6 oracle source, deps, Web UI source, compile.sh, and reference key.

    Args:
        context: OracleContext with destination /app/rebuild and solution/ directory.

    Raises:
        FileNotFoundError: If required oracle artifacts or .reference-key are missing.
    """
    src_tar = context.solution_dir / "opencode-src.tar.xz"
    dep_parts = sorted(context.solution_dir.glob("opencode-deps.tar.xz.*"))
    web_ui_dir = context.solution_dir / "web-ui"
    ref_key = context.solution_dir / ".reference-key"
    if not src_tar.is_file() or not dep_parts:
        raise FileNotFoundError(
            f"missing reference source or dependency archive in {context.solution_dir}"
        )
    if not web_ui_dir.is_dir():
        raise FileNotFoundError(f"missing reference Web UI source directory: {web_ui_dir}")
    if not ref_key.is_file():
        raise FileNotFoundError(f"missing reference key file: {ref_key}")

    context.app.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_tar, context.app / src_tar.name)
    for part in dep_parts:
        shutil.copy2(part, context.app / part.name)
    dst_web = context.app / "web-ui"
    if dst_web.exists():
        shutil.rmtree(dst_web)
    shutil.copytree(web_ui_dir, dst_web)
    shutil.copy2(ref_key, context.app / ".reference-key")
    compile_path = context.app / "compile.sh"
    compile_path.write_text(COMPILE_SH, encoding="utf-8")
    compile_path.chmod(0o755)

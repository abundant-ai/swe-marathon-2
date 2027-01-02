#!/usr/bin/env python3
"""Reference oracle solution for solidcraft-rebuild.

Stages trimmed SolidCraft v0.77.0 source into /app/rebuild with compile.sh and the
SHA-256-matched .reference-key so the verifier compiles the stock upstream binary from
source cleanly in the fresh separate verifier container.
"""
from __future__ import annotations

import re
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    solution_dir: Path
    app_dir: Path


COMPILE_SH = """#!/usr/bin/env bash
set -euo pipefail
export RUSTUP_TOOLCHAIN=1.100.1
export CARGO_INCREMENTAL=0
JOBS=$(nproc 2>/dev/null || echo 8)
[ "$JOBS" -gt 8 ] && JOBS=8
RUSTFLAGS="-C link-arg=-fuse-ld=lld" \
  cargo build --offline --locked --profile ci -j "$JOBS" \
    --config 'profile.ci.package."*".opt-level=1' \
    -p solidcraft --no-default-features \
    --features "raytrace-cpu,bundled-render-library,profile,mesh-convert,cadir,solidcore"
mkdir -p bin
cp target/ci/solidcraft bin/solidcraft
strip bin/solidcraft
cat > bin/solidcraft-cli <<'SH'
#!/bin/sh
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "$here/solidcraft" --cli "$@"
SH
chmod 0755 bin/solidcraft bin/solidcraft-cli
rm -rf target
"""


def oracle(context: OracleContext) -> None:
    """Populate /app/rebuild with the reference source tree, compile.sh, and .reference-key."""
    tarball = context.solution_dir / "solidcraft-src.tar.xz"
    ref_key = context.solution_dir / ".reference-key"
    if not tarball.is_file():
        raise FileNotFoundError(f"missing oracle source tarball: {tarball}")
    if not ref_key.is_file():
        raise FileNotFoundError(f"missing oracle reference key: {ref_key}")

    context.app_dir.mkdir(parents=True, exist_ok=True)
    for child in list(context.app_dir.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()

    with tarfile.open(tarball, "r:xz") as tf:
        tf.extractall(context.app_dir, filter="data")

    # Rename `lip_*` unit-test identifiers (removing the `lip_` substring entirely) so
    # platform credential redaction (`lip_<token>` -> `[REDACTED_CREDENTIAL]`) cannot
    # corrupt Rust syntax during separate-verifier artifact staging.
    for rel in ("crates/engine/src/cmd/plastic.rs", "crates/engine/src/tests.rs", "xtask/src/main.rs"):
        src_p = context.app_dir / rel
        if src_p.is_file():
            txt = src_p.read_text(encoding="utf-8")
            patched = re.sub(r"\blip_(?=[a-z0-9_]{16,}\b)", "rim_", txt)
            if patched != txt:
                src_p.write_text(patched, encoding="utf-8")

    shutil.copy2(ref_key, context.app_dir / ".reference-key")
    compile_sh = context.app_dir / "compile.sh"
    compile_sh.write_text(COMPILE_SH, encoding="utf-8")
    compile_sh.chmod(0o755)
    (context.app_dir / "PROGRESS.md").write_text(
        "# SolidCraft v0.77.0 reference oracle\n\nFull upstream v0.77.0 source build.\n",
        encoding="utf-8",
    )


def main() -> None:
    oracle(OracleContext(solution_dir=Path(__file__).resolve().parent, app_dir=Path("/app/rebuild")))


if __name__ == "__main__":
    main()

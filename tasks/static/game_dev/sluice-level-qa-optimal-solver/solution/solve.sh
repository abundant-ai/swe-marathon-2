#!/usr/bin/env bash
# Builds the reference level checker (solution/oracle, Rust, standard library only) for
# wasm32-wasip1 from its lock file, with no inherited compiler flags or target directory, and
# installs it as /app/audit.wasm.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
cp -R "$here/oracle" "$work/oracle"
export PATH="/usr/local/cargo/bin:$PATH"
export RUSTUP_HOME="${RUSTUP_HOME:-/usr/local/rustup}"
cd "$work/oracle"
env -u RUSTFLAGS -u CARGO_ENCODED_RUSTFLAGS -u CARGO_BUILD_RUSTFLAGS -u CARGO_TARGET_DIR \
    -u CARGO_BUILD_TARGET_DIR -u CARGO_BUILD_TARGET CARGO_HOME="$work/cargo-home" \
    cargo build --release --offline --locked --target wasm32-wasip1 --target-dir "$work/target"
cp "$work/target/wasm32-wasip1/release/audit.wasm" /app/audit.wasm.new
mv /app/audit.wasm.new /app/audit.wasm
rm -rf "$work"
echo "installed /app/audit.wasm"

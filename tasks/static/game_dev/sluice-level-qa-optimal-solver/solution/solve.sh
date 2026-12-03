#!/usr/bin/env bash
# Builds the reference level checker (solution/oracle, Rust, standard library only) for
# wasm32-wasip1 and installs it as /app/audit.wasm.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
cp -R "$here/oracle" "$work/oracle"
export CARGO_HOME="$work/cargo-home"
export PATH="/usr/local/cargo/bin:$PATH"
export RUSTUP_HOME="${RUSTUP_HOME:-/usr/local/rustup}"
cd "$work/oracle"
cargo build --release --offline --target wasm32-wasip1
cp target/wasm32-wasip1/release/audit.wasm /app/audit.wasm.new
mv /app/audit.wasm.new /app/audit.wasm
rm -rf "$work"
echo "installed /app/audit.wasm"

#!/usr/bin/env bash
# Builds the reference AI (solution/oracle: the shared AI crate vfai and the bot crate that
# exports it; Rust, standard library only) for wasm32-wasip1 against the game's engine crate,
# from their lock files, with no inherited compiler flags or target directory, and installs it
# as /app/bot.wasm.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
cp -R /app/engine "$work/engine"
cp -R "$here/oracle/vfai" "$work/vfai"
cp -R "$here/oracle/bot" "$work/bot"
rm -rf "$work/engine/target" "$work/vfai/target" "$work/bot/target"
export PATH="/usr/local/cargo/bin:$PATH"
export RUSTUP_HOME="${RUSTUP_HOME:-/usr/local/rustup}"
cd "$work/bot"
env -u RUSTFLAGS -u CARGO_ENCODED_RUSTFLAGS -u CARGO_BUILD_RUSTFLAGS -u CARGO_TARGET_DIR \
    -u CARGO_BUILD_TARGET_DIR -u CARGO_BUILD_TARGET CARGO_HOME="$work/cargo-home" \
    cargo build --release --offline --locked --target wasm32-wasip1 --target-dir "$work/target"
cp "$work/target/wasm32-wasip1/release/bot.wasm" /app/bot.wasm.new
mv /app/bot.wasm.new /app/bot.wasm
rm -rf "$work"
echo "installed /app/bot.wasm"

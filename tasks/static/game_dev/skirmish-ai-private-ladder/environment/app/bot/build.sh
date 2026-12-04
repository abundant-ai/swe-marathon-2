#!/bin/sh
# Builds this crate for wasm32-wasip1 and installs the module as /app/bot.wasm.
set -eu
cd "$(dirname "$0")"
cargo build --release --offline
cp target/wasm32-wasip1/release/bot.wasm /app/bot.wasm.new
mv /app/bot.wasm.new /app/bot.wasm
echo "installed /app/bot.wasm ($(wc -c < /app/bot.wasm) bytes)"

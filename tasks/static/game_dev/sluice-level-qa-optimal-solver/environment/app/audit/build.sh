#!/bin/sh
# Builds the plugin for the editor's host and installs it as /app/audit.wasm.
set -eu
cd "$(dirname "$0")"
cargo build --release --offline --target wasm32-wasip1
cp target/wasm32-wasip1/release/audit.wasm /app/audit.wasm.new
mv /app/audit.wasm.new /app/audit.wasm
echo "installed /app/audit.wasm ($(wc -c < /app/audit.wasm) bytes)"

#!/bin/bash
set -eu
export CARGO_TARGET_DIR=/tmp/build-target
cargo build --release --offline --locked
mkdir -p bin
cp "$CARGO_TARGET_DIR/release/guard-build-check" bin/guard
chmod 0755 bin/guard

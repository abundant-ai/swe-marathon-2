#!/bin/bash
# Builds decoder/bin/av2dec from the source in decoder/, offline, with the installed tools only.
# For Rust, replace the cc line with:
#   cargo build --offline --release --manifest-path Cargo.toml && cp target/release/av2dec bin/av2dec
set -e
cd "$(dirname "$0")"
mkdir -p bin
cc -std=c17 -O2 -Wall -o bin/av2dec src/main.c

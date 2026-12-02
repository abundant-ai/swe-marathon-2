#!/bin/bash
# Builds environment/samples/: one board per importer and two legacy-format projects, taken from
# KiCad's test data at the release tag (the rest of that data stays hidden test input).
#   scripts/samples/fetch_samples.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/../.." && pwd)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
curl -sSfL --retry 3 -o "$tmp/qa.tar.gz" \
    "https://gitlab.com/kicad/code/kicad/-/archive/10.0.8/kicad-10.0.8.tar.gz?path=qa/data/pcbnew/plugins"
mkdir -p "$tmp/qa-pcb" "$tmp/empty"
tar xzf "$tmp/qa.tar.gz" -C "$tmp/qa-pcb" --strip-components=4
rm -rf "$task/environment/samples"
python3 -I "$task/scripts/harvest/cases.py" "$tmp/cases.jsonl" --part more --demos "$tmp/empty" \
    --templates "$tmp/empty" --qa "$tmp/empty" --qa-pcb "$tmp/qa-pcb" \
    --samples "$task/environment/samples" > /dev/null
find "$task/environment/samples" -type f | sort

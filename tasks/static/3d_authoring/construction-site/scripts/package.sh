#!/bin/sh
# Copy the five runtime inputs into a new release directory, without author logs or credentials.
set -eu
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
destination=${1:?Supply a new package directory}
test ! -e "$destination" || { echo "Package directory already exists" >&2; exit 1; }
mkdir -p "$destination"
for entry in instruction.md task.toml environment solution tests; do
    cp -R "$root/$entry" "$destination/"
done
find "$destination" \( -name __pycache__ -o -name .DS_Store -o -name '*.pyc' -o -name '*.blend1' \) -prune -exec rm -rf {} +

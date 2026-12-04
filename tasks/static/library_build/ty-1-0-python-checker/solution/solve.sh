#!/usr/bin/env bash
# The reference implementation is ty 1.0.0 itself: the official ty-x86_64-unknown-linux-musl
# release archive, checked against its published digest, unpacked into /app/checker/ty-1.0.0/,
# with the launcher `tycheck` in front of it, which runs `ty check` the way the customers' CI
# runs it and prints the diagnostics in the requested form.
#
# The brief rules out running ty's own build, so the check refuses any delivery that holds it,
# except in its reference mode: the seal file copied here holds a random value only this solution
# has, and the checking image holds the digest of exactly this sealed folder
# (tests/parity/seal.py, tests/reference-tree.txt). Everything else is checked as usual.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
archive="$here/release/ty-x86_64-unknown-linux-musl.tar.gz"
want=7a934359c6a7115f0e4ca2c3634b385ec1ef087ba6d7f07b84d2e6ab2240a884
if [ ! -f "$archive" ]; then
  echo "release archive not staged: run scripts/stage_oracle.py before packaging ($archive)" >&2
  exit 1
fi
got=$(sha256sum "$archive" | cut -d' ' -f1)
if [ "$got" != "$want" ]; then
  echo "release archive digest $got, expected $want" >&2
  exit 1
fi
mkdir -p /app/checker/ty-1.0.0
tar -xzf "$archive" -O ty-x86_64-unknown-linux-musl/ty > /app/checker/ty-1.0.0/ty
chmod 0755 /app/checker/ty-1.0.0/ty
install -m 0755 "$here/tycheck" /app/checker/tycheck
install -m 0644 "$here/reference-seal" /app/checker/.reference-seal

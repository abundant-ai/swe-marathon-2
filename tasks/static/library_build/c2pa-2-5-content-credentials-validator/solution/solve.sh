#!/usr/bin/env bash
# The reference validator: a pure-Python implementation of C2PA 2.5 validation (Chapter 14) on top of the standard
# library and cryptography, with its own CBOR, JUMBF, COSE, DER/CMS and container code.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/validator
cp -R "$here/validator/." /app/validator/
chmod +x /app/validator/build.sh /app/validator/bin/c2pav
if id dev >/dev/null 2>&1; then chown -R dev:dev /app/validator; fi

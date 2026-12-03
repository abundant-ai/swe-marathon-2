#!/usr/bin/env bash
# The reference: AVM v1.0.0, the AV2 reference software (BSD 3-Clause Clear License, with the
# Alliance for Open Media Patent License 1.0), as decoder/avm/, built for plain C behind the launcher
# decoder/bin/av2dec by decoder/build.sh. Its header report comes from decoder/hdr/hdr.py, which reads
# each OBU with the syntax structures of the AV2 v1.0.0 specification (decoder/hdr/spec-sdl/).
# upstream/ holds that tree; it is copied over the starter.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/decoder
cp -R "$here/upstream/." /app/decoder/

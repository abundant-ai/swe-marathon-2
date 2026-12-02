#!/bin/bash
set -euo pipefail
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python "$(dirname "$0")/build_site.py" -- /app/construction-site.blend

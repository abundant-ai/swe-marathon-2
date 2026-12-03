#!/usr/bin/env bash
# The reference: a migration agent that carries the reviewed migration of every service of the
# fleet and applies the one that matches the service it is given (solution/reference/agent).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
find /app/agent -mindepth 1 -delete
cp "$here/reference/agent" /app/agent/agent
cp -R "$here/gold" /app/agent/gold

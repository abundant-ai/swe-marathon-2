#!/usr/bin/env bash
# Install the Oddish CLI in a cloud session that reaches Oddish through the connected API host.
#
# Same steps as the official installer (/cli/install.sh): download the release named by the API, check its
# SHA-256, and install the frozen lockfile into ~/.oddish/cli/venv. One difference: the lockfile pins Harbor
# as a GitHub archive URL, which the session proxy refuses, so Harbor is installed from a git clone of the
# same commit instead. Re-run to update.
set -euo pipefail
API="${ODDISH_API_URL:-https://abundant-ai--api.modal.run}"
ROOT="${ODDISH_INSTALL_ROOT:-$HOME/.oddish/cli}"
BIN="${ODDISH_BIN_DIR:-$HOME/.local/bin}"
HARBOR_DIR="${HARBOR_CLONE_DIR:-$HOME/.oddish/harbor-mainline}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

read -r version sha256 url < <(curl -fsS "$API/public/cli/latest?format=text")
curl -fsSL "$url" -o "$tmp/oddish.tar.gz"
echo "$sha256  $tmp/oddish.tar.gz" | sha256sum -c --quiet -
mkdir -p "$ROOT"
rm -rf "$ROOT/oddish-$version"
tar xzf "$tmp/oddish.tar.gz" -C "$ROOT"

(cd "$ROOT/oddish-$version" && uv export --frozen --no-dev --no-emit-project --no-hashes -q -o "$tmp/req.txt")
pin=$(sed -n 's#^harbor @ https://github.com/abundant-ai/harbor-mainline/archive/\([0-9a-f]\{40\}\)\.tar\.gz$#\1#p' "$tmp/req.txt")
[ -n "$pin" ] || { echo "lockfile no longer pins harbor-mainline by archive; use the official installer" >&2; exit 1; }
if [ ! -d "$HARBOR_DIR/.git" ]; then
  GIT_LFS_SKIP_SMUDGE=1 git clone -q --depth 1 https://github.com/abundant-ai/harbor-mainline "$HARBOR_DIR"
fi
git -C "$HARBOR_DIR" fetch -q --depth 1 origin "$pin"
git -C "$HARBOR_DIR" checkout -q "$pin"
sed -i "s#^harbor @ https://github.com/abundant-ai/harbor-mainline/archive/$pin\.tar\.gz#harbor @ file://$HARBOR_DIR#" "$tmp/req.txt"

uv venv -q --clear --python 3.13 "$ROOT/venv"
VIRTUAL_ENV="$ROOT/venv" uv pip install -q --no-deps -r "$tmp/req.txt"
VIRTUAL_ENV="$ROOT/venv" uv pip install -q --no-deps "$ROOT/oddish-$version"
for dist in "$ROOT"/venv/lib/python*/site-packages/oddish-*.dist-info; do printf 'script\n' > "$dist/ODDISH_INSTALL"; done
mkdir -p "$BIN"
ln -sf "$ROOT/venv/bin/oddish" "$BIN/oddish"
echo "installed oddish $version (harbor-mainline $pin)"

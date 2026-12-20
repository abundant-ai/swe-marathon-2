#!/bin/sh
# fetch_pinned.sh URL COMMIT SUMS DEST
#
# Fetches, from the git repository URL at COMMIT, exactly the files listed in SUMS (sha256sum
# format, paths relative to the repository root), checks the SHA-256 of every one of them, and
# leaves them in DEST. It fails unless DEST then holds exactly the listed files and nothing else.
# Network failures are retried with a growing pause; every other attempt asks the server for the
# whole commit instead of a blob-less one, for servers that refuse partial fetches.
set -eu
url=$1
commit=$2
sums=$3
dest=$4
work=$(mktemp -d)
cut -c67- "$sums" | LC_ALL=C sort > "$work/want"
sed 's|^|/|' "$work/want" > "$work/patterns"
git init -q "$work/repo"
cd "$work/repo"
git config core.symlinks false
git config core.sparseCheckout true
git config core.sparseCheckoutCone false
cp "$work/patterns" .git/info/sparse-checkout
git remote add origin "$url"
try=1
until if [ $((try % 2)) = 1 ]; then git fetch -q --depth 1 --filter=blob:none origin "$commit"
      else git fetch -q --depth 1 origin "$commit"; fi; do
    if [ "$try" -ge 6 ]; then
        echo "fetch of $url at $commit failed" >&2
        exit 1
    fi
    sleep $((try * 20))
    try=$((try + 1))
done
try=1
until git -c advice.detachedHead=false checkout -q FETCH_HEAD; do
    if [ "$try" -ge 6 ]; then
        echo "checkout of $commit failed" >&2
        exit 1
    fi
    sleep $((try * 20))
    try=$((try + 1))
done
test "$(git rev-parse HEAD)" = "$commit"
rm -rf .git
find . -type f | sed 's|^\./||' | LC_ALL=C sort > "$work/have"
if ! cmp -s "$work/want" "$work/have"; then
    echo "the checkout of $commit does not hold exactly the listed files" >&2
    diff "$work/want" "$work/have" | head -20 >&2
    exit 1
fi
if [ -n "$(find . ! -type f ! -type d)" ]; then
    echo "the checkout holds entries that are neither files nor folders" >&2
    exit 1
fi
sha256sum --quiet -c "$sums"
mkdir -p "$(dirname "$dest")"
cd /
mv "$work/repo" "$dest"
rm -rf "$work"

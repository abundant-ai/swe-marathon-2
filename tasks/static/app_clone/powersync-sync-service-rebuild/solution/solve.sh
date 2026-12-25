#!/bin/sh
# Reference solution: PowerSync Service 1.29.1 itself (Apache-2.0; powersync-ja/powersync-service
# at tag v1.29.1, commit b12e7776fd842c58cc774f3af97eb05ffbdb47c5), installed as Fieldline. The
# lab's copy of the published image is sealed from the work machine's user, so release.py first
# asks the lab, with the release key only this solution holds, for a readable copy of the image's
# Node build, its musl loader and libraries, and the service's /app tree, without the seal mark
# lines. This script copies it into /app/fieldline/ref, drops what the service never loads at run
# time (TypeScript sources and declarations, source maps, Markdown, test folders), and adds a
# start.sh that configures the service from the FIELDLINE_* settings (fieldline-ref, next to this
# file). smoke.py then starts the installed copy once and validates a small config with it; if
# that fails, the trimmed files are put back and the check runs again. Run as the work machine's
# user.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cat /opt/client/smoke-result.txt 2>/dev/null || true
src=$(/opt/kit/py/bin/python -I -B "$here/release.py")
test -x "$src/usr/local/bin/node"
dst=/app/fieldline
ref="$dst/ref"

copy_reference() {
    rm -rf -- /app/fieldline/ref
    mkdir -p "$ref/usr/local/bin" "$ref/usr" "$ref/lib"
    cp -RP --preserve=mode,timestamps "$src/lib/." "$ref/lib/"
    cp -RP --preserve=mode,timestamps "$src/usr/lib" "$ref/usr/lib"
    cp -P --preserve=mode,timestamps "$src/usr/local/bin/node" "$ref/usr/local/bin/node"
    cp -RP --preserve=mode,timestamps "$src/app" "$ref/app"
    grep -rlE '^//# fl-seal [0-9a-f]{32}$' "$ref/app" 2>/dev/null | while IFS= read -r f; do
        sed -i -E '/^\/\/# fl-seal [0-9a-f]{32}$/d' "$f"
    done
    # Links must stay inside the tree: absolute ones are rewritten relative to the copied root,
    # and any that would still lead outside it, or nowhere, are removed.
    find "$ref" -type l | while IFS= read -r link; do
        target=$(readlink "$link")
        case "$target" in
            /*)
                if [ -e "$ref$target" ]; then
                    rel=$(realpath --relative-to="$(dirname "$link")" "$ref$target")
                    ln -sfn "$rel" "$link"
                else
                    rm -f "$link"
                fi
                ;;
        esac
    done
    find "$ref" -type l | while IFS= read -r link; do
        real=$(realpath -m "$link")
        case "$real" in
            "$ref"/*) [ -e "$link" ] || rm -f "$link" ;;
            *) rm -f "$link" ;;
        esac
    done
}

trim_reference() {
    find "$ref/app" -type f \( -name '*.ts' -o -name '*.mts' -o -name '*.cts' -o -name '*.map' \
        -o -name '*.tsbuildinfo' -o \( -name '*.md' ! -iname 'license*' ! -iname 'notice*' \) \) \
        -delete
    find "$ref/app" -depth -type d -name '__tests__' -exec rm -rf {} +
}

install_start() {
    cp "$here/fieldline-ref" "$dst/fieldline-ref"
    cat > "$dst/start.sh" <<'SH'
#!/bin/sh
here=$(cd "$(dirname "$0")" && pwd)
FIELDLINE_REF_ROOT="$here/ref"
export FIELDLINE_REF_ROOT
exec "$here/fieldline-ref" "$@"
SH
    chmod -R a+rX "$dst"
    chmod 0755 "$dst/start.sh" "$dst/fieldline-ref"
}

copy_reference
trim_reference
install_start
echo "installed reference: $(du -sm "$ref" | cut -f1) MB"
if ! /opt/kit/py/bin/python -I -B "$here/smoke.py"; then
    echo "the trimmed copy did not pass the start check; installing the full copy" >&2
    copy_reference
    install_start
    echo "installed reference: $(du -sm "$ref" | cut -f1) MB"
    /opt/kit/py/bin/python -I -B "$here/smoke.py"
fi

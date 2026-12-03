#!/bin/sh
# Reference solution: PowerSync Service 1.29.1 itself (Apache-2.0; powersync-ja/powersync-service
# at tag v1.29.1, commit b12e7776fd842c58cc774f3af97eb05ffbdb47c5; the TypeScript sources ship in
# the image beside the build), installed as Fieldline. It copies the published image's Node build,
# its musl loader and libraries, and the service's /app tree out of the lab's copy, drops the seal
# mark lines, and adds a start.sh that configures the service from the FIELDLINE_* settings
# (fieldline-ref, next to this file). Run as root on the work machine.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
src=/opt/psref/rootfs
dst=/app/fieldline
ref="$dst/ref"
rm -rf "$ref"
mkdir -p "$ref/usr/local/bin" "$ref/usr" "$ref/lib"
cp -a "$src/lib/." "$ref/lib/"
cp -a "$src/usr/lib" "$ref/usr/lib"
cp -a "$src/usr/local/bin/node" "$ref/usr/local/bin/node"
cp -a "$src/app" "$ref/app"
grep -rlE '^//# fl-seal [0-9a-f]{32}$' "$ref/app" 2>/dev/null | while IFS= read -r f; do
    sed -i -E '/^\/\/# fl-seal [0-9a-f]{32}$/d' "$f"
done
# Links must stay inside the tree: absolute ones are rewritten relative to the copied root, and
# any that would still lead outside it, or nowhere, are removed.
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
chown -R dev:dev "$dst"

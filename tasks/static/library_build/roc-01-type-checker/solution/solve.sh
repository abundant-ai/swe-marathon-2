#!/usr/bin/env bash
# The reference: Roc 0.1.0's own checker, built here from the release's source.
#
# roc-src/ is the source of the 0.1.0 release (tag 0.1.0, the package paths its build.zig.zon
# lists), unchanged; zig-packages/ holds the two Zig packages that source pins, with theirs; zig/ is
# the official Zig 0.17.1 toolchain for linux x86_64, the version the source requires.
# check-only.py adds one build step to the source's build.zig: `roc` built from the release's
# CLI source without LLVM, Binaryen or the link inputs that `roc build` and `roc run` embed, so
# that it needs nothing prebuilt (ATTRIBUTION.txt lists every input with its digest). It is built
# for x86_64-linux-musl, the release's target, optimised for size, and without the table of the
# standard library's compiled code that the release carries as a cache (the compiler builds that
# code itself when it needs it, and a check does not). It is installed with roc-check, which runs
# `roc check` the way the editor reads it, and the visible examples are then checked with it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
jobs="${ROC_BUILD_JOBS:-2}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a  $here/zig/zig-x86_64-linux-0.17.1.tar.xz" | sha256sum -c -
python3 -I -c 'import sys, tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2])' \
    "$here/zig/zig-x86_64-linux-0.17.1.tar.xz" "$work"
zig="$work/zig-x86_64-linux-0.17.1/zig"
"$zig" version | grep -qx '0\.17\.1'

cp -R "$here/roc-src" "$work/roc"
python3 -I "$here/check-only.py" "$work/roc/build.zig"
mkdir -p "$work/global/p" "$work/no-llvm/bin" "$work/no-llvm/include" "$work/no-llvm/lib"
cp "$here"/zig-packages/*.tar.gz "$work/global/p/"

# -Dllvm-path names an empty folder, so the build fetches no prebuilt LLVM bundle; nothing it
# builds for this step links one. ZIG_GLOBAL_CACHE_DIR holds the pinned packages, so nothing is
# fetched at all.
(
    cd "$work/roc"
    ZIG_GLOBAL_CACHE_DIR="$work/global" ZIG_LOCAL_CACHE_DIR="$work/local" \
        "$zig" build check-only -j"$jobs" --summary failures \
        -Doptimize=ReleaseSmall -Dembed-builtin-unit=false -Dtarget=x86_64-linux-musl \
        -Dllvm-path="$work/no-llvm" -Dcompiler-version=0.1.0 \
        --prefix "$work/out"
)
"$work/out/bin/roc" version | grep -q '0\.1\.0'

mkdir -p /app/rebuild
install -m 0755 "$work/out/bin/roc" /app/rebuild/roc
install -m 0755 "$here/roc-check" /app/rebuild/roc-check

# The build agrees with the release build's recorded output on every visible example.
python3 -I /app/examples/run_examples.py /app/rebuild/roc-check

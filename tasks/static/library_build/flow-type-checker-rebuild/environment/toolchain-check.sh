#!/bin/sh
# The toolchain versions both images of this task carry: the working machine and the checking
# machine must run the same ones. Debian 12 keeps these upstream versions for its whole life; the
# Rust toolchain comes with the pinned base image. A build that finds others stops here.
set -eu
py=$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')
go=$(go env GOVERSION)
gxx=$(g++ -dumpfullversion)
gcc=$(gcc -dumpfullversion)
rustc=$(rustc --version | cut -d' ' -f2)
got="python3 $py go $go gcc $gcc g++ $gxx rustc $rustc"
want="python3 3.11.2 go go1.19.8 gcc 12.2.0 g++ 12.2.0 rustc 1.100.0"
if [ "$got" != "$want" ]; then
  echo "toolchain versions: $got; expected $want" >&2
  exit 1
fi
echo "toolchains: $got"

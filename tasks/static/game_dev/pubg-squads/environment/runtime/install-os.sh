#!/bin/sh
set -eu
packages=/app/runtime/ubuntu
(cd "$packages" && sha256sum --quiet -c deb-sha256.txt)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT HUP INT TERM
mkdir -p "$scratch/lists/partial" "$scratch/source-parts"
touch "$scratch/offline.list"
DEBIAN_FRONTEND=noninteractive apt-get \
    -o Dir::Etc::sourcelist="$scratch/offline.list" -o Dir::Etc::sourceparts="$scratch/source-parts" \
    -o Dir::State::lists="$scratch/lists" -o Dpkg::Options::=--force-confold \
    --no-install-recommends -y install "$packages"/*.deb

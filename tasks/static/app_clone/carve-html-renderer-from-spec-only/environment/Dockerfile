FROM ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
# Packages from one dated snapshot of the Ubuntu archive, so that every x86-64 image built from
# these files gets the same versions whenever it is built: the certificates the snapshot's https
# needs come first, from the archive the base image names; then both sources move to it. The ports
# archive (arm64) has no public snapshot, so an arm64 build keeps its live pockets.
# Each fetch is retried and timed out (apt's own retries), and each update and install is tried
# up to four times a minute or more apart, so a slow or briefly failing archive delays the build
# instead of failing it; every attempt reads the same dated snapshot.
# Once the packages are in, apt's sources and settings are put back exactly as the base image had
# them, so apt on this machine reads the standard Ubuntu archive, like any other.
RUN cp -p /etc/apt/sources.list.d/ubuntu.sources /etc/apt/ubuntu.sources.base
ARG APT_SNAPSHOT=20261128T000000Z
RUN printf 'Acquire::Retries "8";\nAcquire::http::Timeout "60";\nAcquire::https::Timeout "60";\n' \
        > /etc/apt/apt.conf.d/80-retries \
    && retry() { n=1; until "$@"; do [ "$n" -ge 4 ] && return 1; sleep $((n * 60)); n=$((n + 1)); done; } \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends ca-certificates' \
    && if grep -q '^URIs: http://ports\.ubuntu\.com/' /etc/apt/sources.list.d/ubuntu.sources; then \
        [ "$(grep -c '^URIs: http://ports\.ubuntu\.com/ubuntu-ports/\?$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ]; \
    else \
        sed -i -E \
            -e "s#^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?\$#URIs: https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" \
            /etc/apt/sources.list.d/ubuntu.sources \
        && [ "$(grep -c '^URIs: https://snapshot.ubuntu.com/ubuntu/' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
        && ! grep -q '^URIs: http://' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python-is-python3 gcc libc6-dev \
        libc6 libgcc-s1 libstdc++6 ca-certificates curl git ripgrep jq xz-utils less procps util-linux' \
    && mv /etc/apt/ubuntu.sources.base /etc/apt/sources.list.d/ubuntu.sources \
    && rm /etc/apt/apt.conf.d/80-retries \
    && ! grep -rqs snapshot /etc/apt \
    && rm -rf /var/lib/apt/lists/*
# Go 1.22.2 and Rust 1.75.0 (rustc, its standard library and cargo) from their own releases, each
# archive pinned by its SHA-256, so every image built from these files has the same toolchains.
# Each download is retried and timed out, and tried again up to four times if its hash differs.
RUN set -e; \
    arch="$(dpkg --print-architecture)"; \
    if [ "$arch" = amd64 ]; then goarch=amd64; target=x86_64-unknown-linux-gnu; \
        go_sum=5901c52b7a78002aeff14a21f93e0f064f74ce1360fce51c6ee68cd471216a17; \
        rustc_sum=2824ba4045acdddfa436da4f0bb72807b64a089aa2e7c9a66ca1a3a571114ce7; \
        std_sum=136b132199f7bbda2aa0bbff6d1e6ae7d5fca2994a2f2a432a5e99de224b6314; \
        cargo_sum=6ac164e7da969a1d524f747f22792e9aa08bc7446f058314445a4f3c1d31a6bd; \
    elif [ "$arch" = arm64 ]; then goarch=arm64; target=aarch64-unknown-linux-gnu; \
        go_sum=36e720b2d564980c162a48c7e97da2e407dfcc4239e1e58d98082dfa2486a0c1; \
        rustc_sum=b1d7bb8b0420b71585cf9c4eb5fd1e986fd83edc2d393510b54a9b20272386a3; \
        std_sum=2ea0dc380ac1fced245bafadafd0da50167a4a416b6011e3d73ba3e657a71d15; \
        cargo_sum=cf367bccbc97ba86b4cf8a0141c9c270523e38f865dc7220b3cfdd79b67200ed; \
    else echo "no pinned toolchains for $arch" >&2; exit 1; fi; \
    fetch() { n=1; until curl -fsSL --retry 8 --retry-delay 15 --retry-all-errors --connect-timeout 30 \
            --max-time 900 -o "$1" "$2" && echo "$3  $1" | sha256sum -c -; do \
        [ "$n" -ge 4 ] && return 1; sleep $((n * 60)); n=$((n + 1)); done; }; \
    mkdir /tmp/toolchains; cd /tmp/toolchains; \
    fetch go.tar.gz "https://dl.google.com/go/go1.22.2.linux-${goarch}.tar.gz" "$go_sum"; \
    tar --no-same-owner -C /usr/local -xzf go.tar.gz; \
    grep -qx 'GOTOOLCHAIN=auto' /usr/local/go/go.env; \
    sed -i 's/^GOTOOLCHAIN=auto$/GOTOOLCHAIN=local/' /usr/local/go/go.env; \
    ln -s /usr/local/go/bin/go /usr/local/go/bin/gofmt /usr/local/bin/; \
    for part in rustc:$rustc_sum rust-std:$std_sum cargo:$cargo_sum; do \
        name=${part%%:*}; \
        fetch "$name.tar.xz" "https://static.rust-lang.org/dist/${name}-1.75.0-${target}.tar.xz" "${part#*:}"; \
        mkdir "$name"; tar --no-same-owner -C "$name" --strip-components=1 -xJf "$name.tar.xz"; \
        bash "$name/install.sh" --prefix=/usr/local --disable-ldconfig > /dev/null; \
    done; \
    cd /; rm -rf /tmp/toolchains; \
    go version; rustc --version; cargo --version
RUN useradd --uid 10001 --create-home dev
COPY spec/ /app/spec/
COPY docs/ /app/docs/
COPY handover.md /app/handover.md
COPY fsmaint-reserve fsmaint-sweep /usr/local/lib/fsmaint/
RUN mkdir -p /app/rebuild \
    && chown -R root:root /app && chmod -R a+rX,go-w /app/spec /app/docs && chmod 0644 /app/handover.md \
    && chmod 1777 /app && chmod 0777 /app/rebuild \
    && chown -R root:root /usr/local/lib/fsmaint && chmod 0700 /usr/local/lib/fsmaint /usr/local/lib/fsmaint/*
COPY path_gate.py /tmp/path_gate.py
# Nothing root may run from PATH or import into python3 is writable by anyone but root (path_gate.py).
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN python3 -I /tmp/path_gate.py && rm -f /tmp/path_gate.py
WORKDIR /app

# The working machine: Debian bookworm with Rust 1.100.0, Python 3.11, Go and a C and C++
# toolchain, the Noir 1.0.0 documentation and standard library, the example packages, and an
# empty folder for the new checker. There is no Noir build of any kind in it. The collect step
# (run as root when the work ends) writes its record of /app/rebuild to the root-only folder
# /var/lib/noircheck-collect.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126
FROM --platform=linux/amd64 ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
         python3 golang-go clang gcc g++ make libc6-dev \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo GOPATH=/home/dev/go GOFLAGS=-mod=mod GOPROXY=off GOTOOLCHAIN=local \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY docs/ /app/docs/
COPY stdlib/ /app/stdlib/
COPY examples/ /app/examples/
COPY CHECKING.md /app/CHECKING.md
COPY hooks/ /usr/local/lib/noircheck/
# Root runs programs by name from its PATH after the work ends (the collect step and the
# copying of the delivered folder), so no directory on that PATH, nothing in one and none of
# their parents may be writable by another user. The Rust image leaves /usr/local/cargo and its
# bin directory writable by everyone; they are closed here, and the whole PATH is checked.
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /home/dev/go /app/rebuild /var/lib/noircheck-collect \
    && chown -R dev:dev /home/dev /app/rebuild \
    && chown root:root /var/lib/noircheck-collect && chmod 0700 /var/lib/noircheck-collect \
    && chmod -R go-w /usr/local/cargo \
    && chown -R root:root /app/docs /app/stdlib /app/examples /app/CHECKING.md /usr/local/lib/noircheck \
    && chmod -R a+rX,go-w /app/docs /app/stdlib /app/examples && chmod 0644 /app/CHECKING.md \
    && chmod 0700 /usr/local/lib/noircheck && chmod 0700 /usr/local/lib/noircheck/* \
    && found=$(find / -xdev -type f \( -name nargo -o -name 'nargo-*' -o -name 'noirc*' \
           -o -name '*noir*.wasm' -o -name 'acvm*' -o -name 'libnoir*' \) ! -name '*.md' -print -quit \
           2>/dev/null || true) \
    && if [ -n "$found" ]; then echo "a Noir build is present: $found" >&2; exit 1; fi \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

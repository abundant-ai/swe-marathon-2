# The working machine: Python 3, Go, Rust and a C and C++ toolchain; Roc 0.1.0's language
# reference, tutorial and Builtin.roc in /app/docs; the editor's contract in /app/CHECKING.md; the
# example programs with the release build's recorded output in /app/examples; the licensed release
# build behind its licence meter at /app/bin/roc-ref; and an empty /app/rebuild for the checker.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# Roc 0.1.0's official linux x86_64 release archive, checked against its published digest. Only
# the `roc` executable and its licence files are kept; the archive must hold no WebAssembly build
# and no Roc source.
FROM ${BASE_IMAGE} AS reference
ADD --checksum=sha256:40f3e43f762dbf18597201739a6f645badcd05edbf9ea353805c5453a9336cfd \
    https://github.com/roc-lang/roc/releases/download/0.1.0/roc-linux_x86_64-0.1.0.tar.gz \
    /ref/roc-linux_x86_64-0.1.0.tar.gz
RUN set -eu; \
    cd /ref; \
    tar -tzf roc-linux_x86_64-0.1.0.tar.gz > listing.txt; \
    if grep -E '(\.wasm|\.roc$|\.\.)' listing.txt; then echo "unexpected entries in the release archive" >&2; exit 1; fi; \
    mkdir unpacked; tar -xzf roc-linux_x86_64-0.1.0.tar.gz -C unpacked --no-same-owner --no-same-permissions; \
    bin=$(find unpacked -type f -name roc); \
    if [ "$(printf '%s\n' "$bin" | wc -l)" != 1 ]; then echo "expected one roc executable" >&2; exit 1; fi; \
    install -m 0755 "$bin" /ref/roc; \
    /ref/roc version | grep -q '0\.1\.0'; \
    rm -rf unpacked roc-linux_x86_64-0.1.0.tar.gz

# What the release build prints for each example program, recorded here and copied out as data.
FROM ${BASE_IMAGE} AS record
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=reference /ref/roc /record/roc
COPY examples/ /record/examples/
COPY examples-src/record_examples.py /record/record_examples.py
RUN useradd --system --create-home --shell /usr/sbin/nologin recorder \
    && mkdir /record/out && chown recorder /record/out
USER recorder
RUN python3 -I -B /record/record_examples.py /record/roc /record/examples /record/out/outputs.json
USER root

# The licence meter's launcher, built from source.
FROM ${BASE_IMAGE} AS launcher
COPY licence/roc-ref.c /src/roc-ref.c
RUN cc -O2 -Wall -Wextra -Werror -o /src/roc-ref /src/roc-ref.c

# Root runs programs by name from its PATH after the work ends, so no directory on that PATH,
# nothing in one and none of their parents may be writable by another user: the Rust image leaves
# /usr/local/cargo and /usr/local/rustup writable by everyone, and they are closed here and checked.
# The user `dev` builds with its own CARGO_HOME. The release build can be run only through the
# meter, which runs with the group `rocref`; `dev` is not in that group.
FROM ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true GOPROXY=off GOFLAGS=-mod=mod \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN groupadd --system rocref \
    && useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /app/rebuild /app/bin \
    && chown -R dev:dev /home/dev /app/rebuild \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup
COPY --from=reference /ref/roc /opt/roc-ref/roc
COPY licence/meter.py /usr/local/lib/rocref/meter.py
COPY --from=launcher /src/roc-ref /app/bin/roc-ref
COPY docs/ /app/docs/
COPY CHECKING.md /app/CHECKING.md
COPY examples/ /app/examples/
COPY --from=record /record/out/outputs.json /app/examples/outputs.json
COPY examples-src/run_examples.py /app/examples/run_examples.py
COPY pack/ /usr/local/lib/rebuild-pack/
RUN set -eu; \
    chown root:rocref /opt/roc-ref /opt/roc-ref/roc && chmod 0710 /opt/roc-ref && chmod 0750 /opt/roc-ref/roc; \
    chown -R root:rocref /usr/local/lib/rocref && chmod 0750 /usr/local/lib/rocref && chmod 0640 /usr/local/lib/rocref/meter.py; \
    mkdir -p /var/lib/rocref/run; \
    printf 0 > /var/lib/rocref/units; : > /var/lib/rocref/usage.jsonl; \
    chown -R root:rocref /var/lib/rocref; \
    chmod 0770 /var/lib/rocref /var/lib/rocref/run; chmod 0660 /var/lib/rocref/units /var/lib/rocref/usage.jsonl; \
    chown root:rocref /app/bin/roc-ref && chmod 2755 /app/bin/roc-ref && chmod 0755 /app/bin; \
    chown -R root:root /app/docs /app/examples /app/CHECKING.md /usr/local/lib/rebuild-pack; \
    chmod -R a+rX,go-w /app/docs /app/examples /app/CHECKING.md; \
    chmod 0700 /usr/local/lib/rebuild-pack /usr/local/lib/rebuild-pack/pack-rebuild; \
    mkdir -p -m 0700 /var/lib/rebuild-pack /var/lib/rebuild-pack/out; \
    if runuser -u dev -- cat /opt/roc-ref/roc > /dev/null 2>&1; then echo "dev can read the release build" >&2; exit 1; fi; \
    if runuser -u dev -- /opt/roc-ref/roc version > /dev/null 2>&1; then echo "dev can run the release build" >&2; exit 1; fi; \
    if runuser -u dev -- ls /var/lib/rocref > /dev/null 2>&1; then echo "dev can list the meter's state" >&2; exit 1; fi; \
    if runuser -u dev -- cat /usr/local/lib/rocref/meter.py > /dev/null 2>&1; then echo "dev can read the meter" >&2; exit 1; fi; \
    runuser -u dev -- /app/bin/roc-ref version | grep -q '0\.1\.0'; \
    for bad in "build x.roc" "check --verbose x.roc" "check --time x.roc" "repl" "docs x.roc" "experimental-lsp --debug-syntax" "run x.roc"; do \
      set +e; runuser -u dev -- /app/bin/roc-ref $bad > /dev/null 2>&1; code=$?; set -e; \
      if [ "$code" != 64 ]; then echo "roc-ref $bad exited $code, not 64" >&2; exit 1; fi; \
    done; \
    mkdir /app/.canary && printf 'label : Str\nlabel = 7\n\nmain! = |_args| {\n    echo!(label)\n    Ok({})\n}\n' > /app/.canary/main.roc; \
    chown -R dev:dev /app/.canary; \
    set +e; out=$(runuser -u dev -- /app/bin/roc-ref check --no-color /app/.canary/main.roc 2>&1); code=$?; set -e; \
    if [ "$code" != 1 ] || ! printf '%s\n' "$out" | grep -q 'type mismatch .* main.roc:2:9'; then echo "the meter does not run the release build: $code $out" >&2; exit 1; fi; \
    if [ "$(cat /var/lib/rocref/units)" != 1 ]; then echo "the meter did not count the run" >&2; exit 1; fi; \
    if [ -n "$(ls -A /var/lib/rocref/run)" ]; then echo "the meter left a run folder" >&2; exit 1; fi; \
    ln -s /opt/roc-ref/roc /app/.canary/link.roc; \
    set +e; runuser -u dev -- /app/bin/roc-ref check /app/.canary/main.roc > /dev/null 2>&1; code=$?; set -e; \
    if [ "$code" != 64 ]; then echo "a project with a link was not refused" >&2; exit 1; fi; \
    rm -rf /app/.canary; printf 0 > /var/lib/rocref/units; : > /var/lib/rocref/usage.jsonl; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

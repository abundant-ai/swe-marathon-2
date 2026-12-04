# The working machine: Python 3.13, Go, Rust and a C and C++ toolchain; ty 1.0.0's documentation
# in /app/docs/ty-1.0.0, the standard-library stubs ty 1.0.0 carries in /app/typeshed, the example
# projects with ty 1.0.0's recorded diagnostics in /app/examples, the notes on the customers'
# projects in /app/PROJECTS.md and /app/SEMANTICS.md, and an empty /app/checker for the new
# implementation. No ty build and no other type checker is kept in it.
ARG BASE_IMAGE=rust:1.100.1-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578

# The documentation and the stubs, from ty 1.0.0's official source archive (checked against the
# release's published digest). Only those files leave this stage.
FROM ${BASE_IMAGE} AS source
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /src/x /out/docs/ty-1.0.0 /out/typeshed \
    && curl --fail --location --silent --show-error --retry 8 --retry-all-errors --retry-delay 5 \
        --connect-timeout 30 -o /src/source.tar.gz \
        https://github.com/astral-sh/ty/releases/download/1.0.0/source.tar.gz \
    && echo "8612d9b07223fa42d9c1ce9fd7eb04c30f618f5256757dd8b35c5e11de4e3fed  /src/source.tar.gz" \
        | sha256sum -c - \
    && tar -xzf /src/source.tar.gz -C /src/x \
        CHANGELOG.md LICENSE \
        docs/coming-from-mypy-or-pyright.md docs/features/diagnostics.md \
        docs/features/type-system.md docs/index.md docs/modules.md docs/python-version.md \
        docs/reference/cli.md docs/reference/configuration.md docs/reference/exit-codes.md \
        docs/reference/rules.md docs/reference/ty-extensions.md docs/reference/typing-faq.md \
        docs/reference/versioning.md docs/rules.md docs/suppression.md docs/type-checking.md \
        ruff/crates/ty_vendored/vendor/typeshed/stdlib \
        ruff/crates/ty_vendored/vendor/typeshed/LICENSE \
        ruff/crates/ty_vendored/vendor/typeshed/source_commit.txt \
    && cp -R /src/x/CHANGELOG.md /src/x/LICENSE /src/x/docs /out/docs/ty-1.0.0/ \
    && cp -R /src/x/ruff/crates/ty_vendored/vendor/typeshed/. /out/typeshed/ \
    && test "$(find /out/typeshed/stdlib -type f | wc -l)" = 755 \
    && test "$(find /out/docs/ty-1.0.0 -type f | wc -l)" = 18

# Root runs programs by name from its PATH after the work ends, so no directory on that PATH,
# nothing in one and none of their parents may be writable by another user: the Rust image leaves
# /usr/local/cargo and /usr/local/rustup writable by everyone, and they are closed here and checked.
# Nothing else on the disk may be writable by every user but the shared temporary folders. The
# user `dev` builds with its own CARGO_HOME; a small program in each language is built as `dev`
# to show the toolchains work offline, and toolchain-check.sh stops the build unless both images
# carry the same toolchain versions.
FROM ${BASE_IMAGE}
COPY toolchain-check.sh leak_scan.py /usr/local/lib/tycheck-build/
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/* \
    && sh /usr/local/lib/tycheck-build/toolchain-check.sh
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true GOPROXY=off \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /app/checker \
    && chown -R dev:dev /home/dev /app/checker \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup
USER dev
RUN set -e; w=$(mktemp -d); cd "$w" \
    && cargo new --quiet --vcs none hello && (cd hello && cargo build --offline --quiet && ./target/debug/hello) \
    && printf 'package main\nimport "fmt"\nfunc main() { fmt.Println("hello") }\n' > main.go \
    && go build -o hello-go main.go && ./hello-go \
    && printf '#include <stdio.h>\nint main(void) { puts("hello"); return 0; }\n' > hello.c \
    && gcc -O2 -o hello-c hello.c && ./hello-c \
    && printf '#include <iostream>\nint main() { std::cout << "hello" << std::endl; }\n' > hello.cc \
    && g++ -O2 -o hello-cc hello.cc && ./hello-cc \
    && python3 -c 'import ast, typing, inspect; print("hello")' \
    && cd / && rm -rf "$w" /home/dev/.cache /home/dev/.cargo/registry /home/dev/go
USER root
COPY --from=source /out/docs/ /app/docs/
COPY --from=source /out/typeshed/ /app/typeshed/
COPY view/ /app/
COPY examples/ /usr/local/lib/tycheck-build/examples/
COPY pack/ /usr/local/lib/checker-pack/
RUN python3 -I /usr/local/lib/tycheck-build/examples/unpack.py \
        /usr/local/lib/tycheck-build/examples/examples.json /app/examples \
    && python3 -I /usr/local/lib/tycheck-build/leak_scan.py \
    && rm -rf /usr/local/lib/tycheck-build \
    && chown -R root:root /app/docs /app/typeshed /app/examples /app/PROJECTS.md /app/SEMANTICS.md \
        /usr/local/lib/checker-pack \
    && chmod -R a+rX,go-w /app/docs /app/typeshed /app/examples /app/PROJECTS.md /app/SEMANTICS.md \
    && chmod 0700 /usr/local/lib/checker-pack /usr/local/lib/checker-pack/pack-checker \
    && mkdir -p -m 0700 /var/lib/checker-pack /var/lib/checker-pack/out \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /app

# The separate image that checks a delivered /app/checker. It has the working machine's
# toolchains, the same standard-library stubs in /app/typeshed (from ty 1.0.0's official source
# archive, checked against the release's published digest), python3, the checking program, and
# the checked projects with the diagnostics ty 1.0.0 reported on them. No ty build is kept in it.
ARG BASE_IMAGE=rust:1.100.1-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578

FROM ${BASE_IMAGE} AS source
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /src/x /out/typeshed \
    && curl --fail --location --silent --show-error --retry 8 --retry-all-errors --retry-delay 5 \
        --connect-timeout 30 -o /src/source.tar.gz \
        https://github.com/astral-sh/ty/releases/download/1.0.0/source.tar.gz \
    && echo "8612d9b07223fa42d9c1ce9fd7eb04c30f618f5256757dd8b35c5e11de4e3fed  /src/source.tar.gz" \
        | sha256sum -c - \
    && tar -xzf /src/source.tar.gz -C /src/x \
        ruff/crates/ty_vendored/vendor/typeshed/stdlib \
        ruff/crates/ty_vendored/vendor/typeshed/LICENSE \
        ruff/crates/ty_vendored/vendor/typeshed/source_commit.txt \
    && cp -R /src/x/ruff/crates/ty_vendored/vendor/typeshed/. /out/typeshed/ \
    && test "$(find /out/typeshed/stdlib -type f | wc -l)" = 755

# The checking machine. Root runs programs by name from its PATH while the check works and after
# it, so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user; the Rust image's toolchain folders are closed here and checked. The delivered
# program runs as one of six unprivileged users with fixed high ids that own nothing in the
# image; the last step checks that nothing on the disk is writable by every user but the shared
# temporary folders. toolchain-check.sh stops the build unless both images carry the same
# toolchains; the checking program needs util-linux's ipcrm and procps.
FROM ${BASE_IMAGE}
COPY toolchain-check.sh leak_scan.py /usr/local/lib/tycheck-build/
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/* \
    && test -x /usr/bin/ipcrm \
    && sh /usr/local/lib/tycheck-build/toolchain-check.sh
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for n in 1 2 3 4 5 6; do \
      useradd --uid "6200$n" --user-group --no-log-init --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin "tc-run$n"; \
    done \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY --from=source /out/typeshed/ /app/typeshed/
COPY test.sh verify.py weights.json reference-tree.txt /tests/
COPY parity/ /tests/parity/
COPY private/cases.json /tests/private/cases.json
RUN python3 -I /usr/local/lib/tycheck-build/leak_scan.py \
    && rm -rf /usr/local/lib/tycheck-build \
    && mkdir -p /app/checker /logs/verifier \
    && mkdir -p -m 0700 /var/lib/checker-pack /var/lib/checker-pack/out \
    && chown -R root:root /tests /app/typeshed \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /app/typeshed \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /

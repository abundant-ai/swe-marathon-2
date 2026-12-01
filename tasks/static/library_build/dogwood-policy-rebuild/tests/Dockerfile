# The separate image that builds and checks the submitted project. It holds the same Rust
# toolchain and crate registry as the working machine, python3, the checking program, the private
# cases, their expected results, recorded while this image is built, and the digests of Dogwood's
# own source files, of their lines and of the release build. No dogwood build is left in it.
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# Dogwood 1.2.0 as released: the published dogwood-cli package (from tag commit 8ffd2106) with its
# published Cargo.lock, every dependency vendored from crates.io and checked against that lock,
# built for the image's own glibc target and linked statically. The digests of Dogwood's own
# source files, and of the build, are listed, and the sources kept apart in /opt/upstream-src,
# before its crates leave the registry, which must then hold exactly the crates of registry.txt.
# The other image's Dockerfile has the same stage, so both images carry the same build.
FROM ${RUST_IMAGE} AS release
ARG CARGO_BUILD_JOBS=4
ADD --checksum=sha256:2390e687a9101ba29a7a949bef711c5d6ae5926dcdecd427d71d9424f3c211b0 \
    https://static.crates.io/crates/dogwood-cli/dogwood-cli-1.2.0.crate /tmp/dogwood-cli-1.2.0.crate
COPY registry.txt /opt/registry.txt
RUN set -eu; \
    tar -xzf /tmp/dogwood-cli-1.2.0.crate -C /opt --no-same-owner; \
    cd /opt/dogwood-cli-1.2.0; \
    for try in 1 2 3 4 5; do \
      if cargo vendor --locked --versioned-dirs /opt/registry > /opt/vendor-source.toml; then break; fi; \
      if [ "$try" = 5 ]; then exit 1; fi; rm -rf /opt/registry; sleep $((try * 15)); \
    done; \
    rm -r /usr/local/cargo/registry; \
    mkdir -p .cargo; cp /opt/vendor-source.toml .cargo/config.toml; \
    triple=$(rustc -vV | sed -n 's/^host: //p'); \
    CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_INCREMENTAL=0 RUSTFLAGS="-C target-feature=+crt-static" \
      cargo build --release --locked --offline --features experimental-arithmetic --target "$triple"; \
    cp "target/$triple/release/dogwood" /opt/dogwood-release; \
    if readelf -l /opt/dogwood-release | grep -q INTERP; then echo "the release build is not static" >&2; exit 1; fi; \
    rm -rf target /usr/local/cargo/registry; \
    find /opt/dogwood-cli-1.2.0/src /opt/registry/dogwood-language-1.2.0 /opt/registry/dogwood-ops-1.2.0 \
         /opt/registry/dogwood-formatter-1.2.0 /opt/registry/dogwood-syntax-1.2.0 \
         -type f \( -name '*.rs' -o -name '*.pest' \) -exec sh -c 'for f; do \
           if [ "$(tr -d " \t\r\n" < "$f" | wc -c)" -ge 400 ]; then \
             echo "exact $(sha256sum < "$f" | cut -d" " -f1)"; \
             echo "squeezed $(tr -d " \t\r\n" < "$f" | sha256sum | cut -d" " -f1)"; \
           fi; done' sh {} + | sort -u > /opt/upstream-sources.txt; \
    echo "binary $(sha256sum < /opt/dogwood-release | cut -d' ' -f1) $(stat -c %s /opt/dogwood-release)" \
      >> /opt/upstream-sources.txt; \
    mkdir /opt/upstream-src; cp -R /opt/dogwood-cli-1.2.0/src /opt/upstream-src/dogwood-cli; \
    for c in language ops formatter syntax; do cp -R "/opt/registry/dogwood-$c-1.2.0" "/opt/upstream-src/dogwood-$c"; done; \
    rm -r /opt/registry/dogwood-language-1.2.0 /opt/registry/dogwood-ops-1.2.0 \
          /opt/registry/dogwood-formatter-1.2.0 /opt/registry/dogwood-syntax-1.2.0; \
    ls /opt/registry | diff - /opt/registry.txt; \
    chmod -R a+rX /opt/registry

# Expected results: every private case run three times through the release build, the way the
# check runs it; a case without a single answer stops the build. The program is named `dogwood`,
# as a submitted build is installed, because its usage text names the file it was started as. The
# digests of the counted lines of Dogwood's own sources are listed here too, by the check's code.
FROM ${RUST_IMAGE} AS record
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=release /opt/dogwood-release /opt/release/dogwood
COPY --from=release /opt/upstream-src /record/upstream-src
COPY verifier/ /record/verifier/
COPY record.py /record/record.py
COPY private/cases.jsonl /record/private/cases.jsonl
COPY private/bundles/ /record/private/bundles/
RUN python3 -I -B -c "import sys; sys.path.insert(0, '/record'); from verifier import fingerprint, integrity; \
      print(integrity.write_line_keys('/record/upstream-src', '/record/upstream-lines.txt'), 'line digests'); \
      print(fingerprint.write_upstream('/record/upstream-src', '/record/upstream-fingerprints.txt'), 'fingerprints')"
RUN python3 -I -B /record/record.py /opt/release/dogwood /record/private /record/gold.jsonl \
      /record/gold-meta.json

# The checking machine. Root runs programs by name from its PATH while the check works and after it
# (root runs `tar` on the output folder afterwards), so no directory on that PATH, nothing in one
# and none of their parents may be writable by another user. The Rust image leaves its toolchain
# (/usr/local/cargo and /usr/local/rustup) writable by everyone: here all of it is closed, so the
# build and the runs can write nowhere but their own folders and the shared temporary directories,
# which the check sweeps; the last step checks that nothing else on the disk is writable by every
# user. Python and Perl run for root only (the check is root's; the build and the runs are not).
FROM ${RUST_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=release /opt/registry /opt/cargo-registry
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --system --create-home --shell /usr/sbin/nologin builder \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && chmod 0700 "$(readlink -f /usr/bin/python3)" /usr/bin/perl /usr/bin/perl5.* \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY cargo-config.toml /opt/build/cargo-config.toml
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/cases.jsonl /tests/private/cases.jsonl
COPY private/bundles/ /tests/private/bundles/
COPY --from=record /record/gold.jsonl /record/gold-meta.json /tests/private/
COPY --from=record /record/upstream-lines.txt /tests/upstream-lines.txt
COPY --from=record /record/upstream-fingerprints.txt /tests/upstream-fingerprints.txt
COPY reference-tree.txt /tests/reference-tree.txt
COPY --from=release /opt/upstream-sources.txt /tests/upstream-sources.txt
RUN mkdir -p /app /logs/verifier \
    && mkdir -p -m 0700 /var/lib/fsmaint \
    && chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /

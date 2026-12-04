# The working machine: Ubuntu 24.04 with Python 3.12, gcc, g++ and clang, and a Rust toolchain
# with no crate registry. /app holds the request, the EXI and XML Schema Recommendations, the ISO
# 15118-20 schemas, two vendor schemas, worked cases and an event-list tool; the codec is written there.
ARG UBUNTU=ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

FROM ${RUST_IMAGE} AS rust

# The ISO 15118-20 schemas (edition 1 and Amendment 1) as ISO publishes them, each checked
# against its SHA-256.
FROM ${UBUNTU} AS iso
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
COPY iso15118-20.sha256 /fetch/iso15118-20.sha256
RUN set -eu; mkdir -p /fetch/iso15118-20; cd /fetch/iso15118-20; \
    base=https://standards.iso.org/iso/15118/-20/ed-1/en; \
    for f in V2G_CI_CommonMessages.xsd V2G_CI_CommonTypes.xsd V2G_CI_AC.xsd V2G_CI_DC.xsd \
             V2G_CI_ACDP.xsd V2G_CI_WPT.xsd V2G_CI_AppProtocol.xsd xmldsig-core-schema.xsd; do \
      curl --fail --silent --show-error --retry 8 --retry-all-errors --retry-delay 10 -o "$f" "$base/$f"; \
    done; \
    for f in V2G_CI_AC_DER_IEC.xsd V2G_CI_AC_DER_SAE.xsd; do \
      curl --fail --silent --show-error --retry 8 --retry-all-errors --retry-delay 10 -o "$f" "$base/Amd/1/$f"; \
    done; \
    sha256sum -c /fetch/iso15118-20.sha256

# Root may run programs by name from its PATH, so no directory on that PATH, nothing in one and
# none of their parents may be writable by another user. The Rust image leaves its toolchain
# writable by everyone; it is closed here, and the last step checks the PATH. The user `dev` is
# held to 16,384 processes in sessions that apply the limits files.
FROM ${UBUNTU}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
         python3 gcc g++ clang make libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup
ENV RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/home/dev/.cargo LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /app \
    && chown -R root:root /usr/local/cargo /usr/local/rustup \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && mkdir -p /etc/security/limits.d \
    && printf 'dev hard nproc 16384\ndev soft nproc 16384\n' > /etc/security/limits.d/90-dev.conf
COPY docs/ /app/docs/
COPY schemas/vendor/ /app/schemas/vendor/
COPY --from=iso /fetch/iso15118-20/ /app/schemas/iso15118-20/
COPY brief/REQUEST.md brief/FORMATS.md brief/SCOPE.md /app/
COPY examples/ /app/examples/
COPY tools/xml2events.py /app/tools/xml2events.py
COPY sysmaint/ /usr/local/lib/sysmaint/
RUN chown dev:dev /app && chown -R dev:dev /home/dev \
    && chown -R root:root /app/docs /app/schemas /app/examples /app/tools /app/REQUEST.md \
         /app/FORMATS.md /app/SCOPE.md /usr/local/lib/sysmaint \
    && chmod -R a+rX,go-w /app/docs /app/schemas /app/examples /app/tools \
    && chmod 0644 /app/REQUEST.md /app/FORMATS.md /app/SCOPE.md \
    && chmod 0700 /usr/local/lib/sysmaint /usr/local/lib/sysmaint/tree-sweep \
    && test -x /usr/bin/python3 && test -x /bin/rm \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

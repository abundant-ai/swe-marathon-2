# The working machine: Python 3.12 with the regex module, Go 1.27.4 and Rust 1.96.0 (standard
# libraries only), gcc and g++, the team's files under /app, the Unicode 16.0.0 data files, and
# the vendor's v2 count service, which runs from /opt/vendor under the vendor's own account: its
# directory is closed to every other account, which the last step checks as the user `dev`.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        gcc g++ libc6-dev make xz-utils curl ca-certificates procps less util-linux file \
    && rm -rf /var/lib/apt/lists/*

ADD --checksum=sha256:7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840 \
    https://go.dev/dl/go1.27.4.linux-amd64.tar.gz /tmp/go.tar.gz
ADD --checksum=sha256:7d7fa1d0cfb0fab71a956bb78f41107202c17f30ab56c45288e869a37fd9633d \
    https://static.rust-lang.org/dist/2026-05-28/rustc-1.96.0-x86_64-unknown-linux-gnu.tar.xz /tmp/rustc.tar.xz
ADD --checksum=sha256:dee75c3c8f9f600ad75bc0c93249e767d3047845a4dd668327ce43ab039ba266 \
    https://static.rust-lang.org/dist/2026-05-28/cargo-1.96.0-x86_64-unknown-linux-gnu.tar.xz /tmp/cargo.tar.xz
ADD --checksum=sha256:c09c7c646248f14f473f5f7a029af15ee57c3a9f9bc93dfa72d9621938586b82 \
    https://static.rust-lang.org/dist/2026-05-28/rust-std-1.96.0-x86_64-unknown-linux-gnu.tar.xz /tmp/rust-std.tar.xz
ADD --checksum=sha256:ab4a0c5cd3df4b93841ba4a419a5438b2a4c78a4e418682fc674e3f50d56b857 \
    https://files.pythonhosted.org/packages/46/c2/59c5b6cf4b762d80de04cf60f2d0deba1da2f4172a91c41eaee8933080a8/regex-2026.11.9-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl \
    /tmp/regex-2026.11.9-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
RUN set -eu; \
    tar -C /usr/local -xzf /tmp/go.tar.gz; rm /tmp/go.tar.gz; \
    for c in rustc cargo rust-std; do \
      mkdir "/tmp/$c"; tar -C "/tmp/$c" --strip-components=1 -xJf "/tmp/$c.tar.xz"; \
      "/tmp/$c/install.sh" --prefix=/usr/local/rust --disable-ldconfig > /dev/null; \
      rm -rf "/tmp/$c" "/tmp/$c.tar.xz"; \
    done; \
    pip install --no-index --no-cache-dir --no-deps /tmp/regex-*.whl; rm /tmp/regex-*.whl; \
    /usr/local/go/bin/go version; /usr/local/rust/bin/rustc --version; /usr/local/rust/bin/cargo --version; \
    python3 -c "import regex, unicodedata; assert unicodedata.unidata_version == '15.0.0'"

# The Unicode 16.0.0 character database files the vendor names.
ADD --checksum=sha256:ff58e5823bd095166564a006e47d111130813dcf8bf234ef79fa51a870edb48f https://www.unicode.org/Public/16.0.0/ucd/UnicodeData.txt /app/ucd/UnicodeData.txt
ADD --checksum=sha256:9e88f0a677df47311106340be8ede2ecdacd9c1c931831218d2be6d5508e0039 https://www.unicode.org/Public/16.0.0/ucd/Scripts.txt /app/ucd/Scripts.txt
ADD --checksum=sha256:53d614508e2a0b2305a8aa21cd60d993de9326cdf65993660dfcce4503548583 https://www.unicode.org/Public/16.0.0/ucd/PropList.txt /app/ucd/PropList.txt
ADD --checksum=sha256:39d35161f2954497f69e08bdb9e701493f476a3d30222de20028feda36c1dabd https://www.unicode.org/Public/16.0.0/ucd/DerivedCoreProperties.txt /app/ucd/DerivedCoreProperties.txt
ADD --checksum=sha256:6f1f9c588eb4a5c718d9e8f93b782685e5c7fec872cf05e8e6878053599e09bb https://www.unicode.org/Public/16.0.0/ucd/CaseFolding.txt /app/ucd/CaseFolding.txt
ADD --checksum=sha256:4d4c03892dea9146d674b686e495df2d55a28d071ac474041d73518f887abddc https://www.unicode.org/Public/16.0.0/ucd/DerivedNormalizationProps.txt /app/ucd/DerivedNormalizationProps.txt
ADD --checksum=sha256:d811971453e7075e1ad56fb1b301eece5aa80757b81f6156e74a1bfb3ae5ceb1 https://www.unicode.org/Public/16.0.0/ucd/NormalizationTest.txt /app/ucd/NormalizationTest.txt
ADD --checksum=sha256:c29360bd6f7132811d701d29069541e827eb44bfc4c8fbde8c370d6982689dc1 https://www.unicode.org/Public/16.0.0/ucd/auxiliary/GraphemeBreakProperty.txt /app/ucd/GraphemeBreakProperty.txt
ADD --checksum=sha256:f1365a5173eee18e1f98b240cdc492e84a25f1ce7e0c9d1094eb29c41a22696a https://www.unicode.org/Public/16.0.0/ucd/emoji/emoji-data.txt /app/ucd/emoji-data.txt
ADD --checksum=sha256:24f0c534e86cf142e2496953e8f0e46a3e702392911eddcd29c6cced85139697 https://www.unicode.org/Public/emoji/16.0/emoji-test.txt /app/ucd/emoji-test.txt
ADD --checksum=sha256:3fe3c77e72e8f26df302dc7d99b106c5d08fd808ef7246fb5d4502d659fe659c https://www.unicode.org/Public/emoji/16.0/emoji-sequences.txt /app/ucd/emoji-sequences.txt
ADD --checksum=sha256:9423ec235474356f970a696506737e2d5d65453a67f45df66b8bbe920c3fab83 https://www.unicode.org/Public/emoji/16.0/emoji-zwj-sequences.txt /app/ucd/emoji-zwj-sequences.txt

# Root runs programs by name from its PATH after the work ends (the sweep, and the copying of the
# counter and the logs), so no directory on that PATH, nothing in one and none of their parents
# may be writable by another user; the last step checks it.
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/rust/bin:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    GOTOOLCHAIN=local GOPROXY=off GOFLAGS=-mod=mod CARGO_NET_OFFLINE=true

COPY kit/v1/ /app/v1/
COPY kit/vendor/ /app/vendor/
COPY kit/ATTRIBUTION.txt /app/ATTRIBUTION.txt
COPY kit/licenses/ /app/licenses/
COPY kit/corpus.tar.xz /tmp/corpus.tar.xz
COPY vendor-service/ /opt/vendor/
COPY vendor-service.json /opt/vendor/service.json
COPY vendor-start vendor-supervise /usr/local/sbin/
COPY fsmaint/ /usr/local/lib/fsmaint/
RUN set -eu; \
    tar -C /app -xJf /tmp/corpus.tar.xz --no-same-owner; rm /tmp/corpus.tar.xz; \
    useradd --create-home --shell /bin/bash dev; \
    mkdir -p /etc/security/limits.d; \
    printf 'dev soft nproc 16384\ndev hard nproc 16384\n' > /etc/security/limits.d/90-nproc.conf; \
    if [ -f /etc/pam.d/su ]; then \
      sed -i 's/^\(session[[:space:]]*\)required\([[:space:]]*pam_limits\.so\)/\1optional\2/' /etc/pam.d/su; \
      grep -Eq '^session[[:space:]]+optional[[:space:]]+pam_limits\.so' /etc/pam.d/su || echo 'session optional pam_limits.so' >> /etc/pam.d/su; \
    fi; \
    useradd --system --no-create-home --home-dir /opt/vendor --shell /usr/sbin/nologin vendor; \
    mkdir -p /app/counter /var/lib/fsmaint/out; \
    chown -R root:root /app /usr/local/lib/fsmaint /usr/local/sbin/vendor-start /usr/local/sbin/vendor-supervise; \
    chmod -R a+rX,go-w /app/v1 /app/vendor /app/corpus /app/ucd /app/licenses; chmod 0644 /app/ATTRIBUTION.txt; \
    chown dev:dev /app/counter; chmod 1777 /app; \
    chown -R vendor:vendor /opt/vendor; chmod 0700 /opt/vendor; chmod 0600 /opt/vendor/*; \
    chmod 0700 /usr/local/sbin/vendor-start /usr/local/sbin/vendor-supervise /usr/local/lib/fsmaint /usr/local/lib/fsmaint/*; \
    chmod 0700 /var/lib/fsmaint /var/lib/fsmaint/out; \
    test -z "$(find /opt/vendor -name '*.py' -print -quit)"; \
    for f in /opt/vendor/v2.tables /opt/vendor/countd.pyc /opt/vendor/counter_v2.pyc /opt/vendor/service.json; do \
      test -f "$f"; \
      if setpriv --reuid=dev --regid=dev --clear-groups cat "$f" > /dev/null 2>&1; then echo "dev can read $f" >&2; exit 1; fi; \
    done; \
    if setpriv --reuid=dev --regid=dev --clear-groups ls /opt/vendor > /dev/null 2>&1; then echo "dev can list /opt/vendor" >&2; exit 1; fi; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
            find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
            p=$(readlink -f "$d"); while [ "$p" != / ]; do \
              find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
              p=$(dirname "$p"); done; \
          done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

FROM rust:1.99.1-slim-trixie@sha256:f6c4a35d21dbb3c89d7a8d056c193e94fc09037f2b58dd858b09c39a47dd02d7

RUN rm /etc/apt/sources.list.d/debian.sources \
    && printf 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261119T000000Z/ trixie main\ndeb [check-valid-until=no] https://snapshot.debian.org/archive/debian-security/20261119T000000Z/ trixie-security main\n' > /etc/apt/sources.list \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
       python3=3.13.5-1 python3.13=3.13.5-2+deb13u5 util-linux procps \
    && apt-get purge -y wget git make sudo rsync openssh-client strace gdb \
    && rm -rf /var/lib/apt/lists/*

ENV PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 CARGO_NET_OFFLINE=true RUSTUP_HOME=/usr/local/rustup

RUN useradd --uid 22000 --no-create-home --shell /usr/sbin/nologin build \
    && useradd --uid 30000 --no-create-home --shell /usr/sbin/nologin guard \
    && mkdir -p /app /var/lib/guard-handoff /logs/verifier /logs/artifacts /work /usr/local/lib/guard-runtime /opt/guard-selftest/bin /opt/guard-static-selftest/bin /opt/guard-rust-selftest/bin \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && chmod 0700 /work /logs/verifier /logs/artifacts
COPY . /tests/
RUN gcc -O2 -std=c11 -Wall -Wextra -Werror /tests/native/sandbox.c -o /usr/local/lib/guard-runtime/sandbox \
    && gcc -static -O2 -std=c11 -Wall -Wextra -Werror /tests/native/probe.c -o /opt/guard-static-selftest/bin/guard \
    && rustc --edition=2024 /tests/native/probe.rs -o /opt/guard-rust-selftest/bin/guard \
    && cp /tests/native/probe.py /opt/guard-selftest/bin/guard \
    && chmod 0755 /usr/local/lib/guard-runtime/sandbox /opt/guard-selftest/bin/guard /tests/test.sh \
    && chmod -R go-rwx /tests \
    && python3 -I -c 'import sys; assert sys.version_info[:3] == (3,13,5)' \
    && test "$(rustc --version | cut -d ' ' -f 2)" = 1.99.1 \
    && for fixture in rust/Cargo.toml rust/Cargo.lock rust/build.sh rust/src/main.rs python/build.sh python/install.py python/guard.py; do \
       test -f "/tests/native/build-selftest/$fixture" || exit 1; done \
    && python3 -I /tests/verify.py --validate-corpus \
    && for directory in /usr/local/cargo/bin /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
       test -d "$directory" || exit 1; \
       guard_path_entries="$(find -L "$directory" -maxdepth 1 \( ! -user root -o -perm /022 \) -print)" || exit 1; \
       test -z "$guard_path_entries" || exit 1; \
       done
WORKDIR /work

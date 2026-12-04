FROM rust:1.99.1-slim-trixie@sha256:f6c4a35d21dbb3c89d7a8d056c193e94fc09037f2b58dd858b09c39a47dd02d7

RUN rm /etc/apt/sources.list.d/debian.sources \
    && printf 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261119T000000Z/ trixie main\ndeb [check-valid-until=no] https://snapshot.debian.org/archive/debian-security/20261119T000000Z/ trixie-security main\n' > /etc/apt/sources.list \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
       python3=3.13.5-1 python3.13=3.13.5-2+deb13u5 util-linux procps \
       bash-doc=5.2.37-2 zsh-doc=5.9-8 git-man=1:2.47.3-0+deb13u1 \
    && apt-get purge -y wget git make sudo rsync openssh-client strace gdb \
    && rm -rf /var/lib/apt/lists/*

ENV PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 CARGO_NET_OFFLINE=true \
    RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/home/dev/.cargo

RUN useradd --create-home --shell /bin/bash --uid 1000 dev \
    && mkdir -p /app/guard /app/docs/upstream/bash /app/docs/upstream/zsh /home/dev/.cargo /var/lib/guard-handoff /usr/local/lib/guard-handoff \
    && cp -a /usr/share/doc/bash/bashref.html /app/docs/upstream/bash/ \
    && cp -a /usr/share/doc/bash-doc/copyright /app/docs/upstream/bash/ \
    && cp -a /usr/share/doc/zsh-common/html /app/docs/upstream/zsh/ \
    && cp -a /usr/share/doc/zsh-doc/copyright /app/docs/upstream/zsh/ \
    && cp -a /usr/share/doc/git-man /app/docs/upstream/git \
    && cp -a /usr/share/man/man1/git*.1.gz /usr/share/man/man5/git*.5.gz /usr/share/man/man7/git*.7.gz /app/docs/upstream/git/ \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && chown dev:dev /app/guard /home/dev/.cargo \
    && chmod 0700 /var/lib/guard-handoff /usr/local/lib/guard-handoff

COPY docs/ /app/docs/
COPY platform/ /app/platform/
COPY tickets/ /app/tickets/
COPY policies/ /app/policies/
COPY snapshots/ /app/snapshots/
COPY examples/ /app/examples/
COPY bin/ /app/bin/
COPY support/collect.py /usr/local/lib/guard-handoff/collect.py

RUN chmod -R go-w /app /usr/local/lib/guard-handoff \
    && chmod 0755 /app/bin/check_examples \
    && chown -R dev:dev /app/guard \
    && python3 -I -c 'import sys; assert sys.version_info[:3] == (3,13,5)' \
    && test "$(rustc --version | cut -d ' ' -f 2)" = 1.99.1 \
    && ! python3 -I -c 'import pip' 2>/dev/null \
    && ! python3 -I -c 'import ensurepip' 2>/dev/null \
    && for tool in zsh git node npm make sudo rsync ssh strace gdb wget; do \
       if command -v "$tool"; then exit 1; fi; done \
    && for directory in /usr/local/cargo/bin /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
       test -d "$directory" || exit 1; \
       guard_path_entries="$(find -L "$directory" -maxdepth 1 \( ! -user root -o -perm /022 \) -print)" || exit 1; \
       test -z "$guard_path_entries" || exit 1; \
       done
WORKDIR /app

# The working machine: Rust 1.100 (std only), g++ (C++20) and Python 3.13, with no network; the current
# engine, the customer material and the docs in /app; and an empty /app/engine for the new engine.
ARG RUST_IMAGE=rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578

# The three public vocabularies, converted from their published tokenizer files (Apache-2.0; the licence
# text and the attribution are in app/vocab/), pinned by revision and digest; every fetch is retried.
FROM ${RUST_IMAGE} AS vocab
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN mkdir /src \
    && cd /src \
    && fetch() { curl -fsSL --retry 8 --retry-all-errors --retry-delay 5 -o "$1" "$2"; } \
    && fetch qwen3.json https://huggingface.co/Qwen/Qwen3-8B/resolve/b968826d9c46dd6066d109eabc6255188de91218/tokenizer.json \
    && fetch o200k.json https://huggingface.co/openai/gpt-oss-20b/resolve/6cee5e81ee83917806bbde320786a8fb61efebee/tokenizer.json \
    && fetch tekken.json https://huggingface.co/mistralai/Mistral-Nemo-Instruct-2407/resolve/04d8a90549d23fc6bd7f642064003592df51e9b3/tekken.json \
    && printf '%s  %s\n' \
         aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4 qwen3.json \
         0614fe83cadab421296e664e1f48f4261fa8fef6e03e63bb75c20f38e37d07d3 o200k.json \
         eccd1665d2e477697c33cb7f0daa6f6dfefc57a0a6bceb66d4be52952f827516 tekken.json | sha256sum -c -
COPY app/vocab/convert.py /src/convert.py
RUN mkdir /out \
    && python3 -I /src/convert.py qwen3 /src/qwen3.json /out/qwen3.vocab \
    && python3 -I /src/convert.py o200k /src/o200k.json /out/o200k.vocab \
    && python3 -I /src/convert.py tekken /src/tekken.json /out/tekken.vocab \
    && printf '%s  %s\n' \
         f5a9d2a24aba88f71c7d071722af4452960add72ed050d6d4fe3bbebf8acb481 /out/qwen3.vocab \
         71ac9ae993c9be2e495b24ff84017f0aca3461787aa96258e02593dd66b5595d /out/o200k.vocab \
         a7380dc2ebeec84dd48c7b3880b29a841623241b81627a3a597c60eb7fc165e7 /out/tekken.vocab | sha256sum -c -

# Root runs programs by name from its PATH when the session ends (the hand-off, and the copy of
# /app/engine), so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user: the Rust image leaves /usr/local/cargo and /usr/local/rustup writable by everyone, and
# they are closed here and checked, exactly as on the build machine. The user builds with its own
# CARGO_HOME; a small Rust crate, a C++ file and a Python line are built and run as `dev`, offline, so the
# toolchains are known to work for an unprivileged user with the toolchain folders closed.
FROM ${RUST_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 g++ procps util-linux \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /app/engine /var/lib/ssm-handoff \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && d=$(mktemp -d) && chown dev:dev "$d" \
    && runuser -u dev -- env -i PATH=/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin \
         HOME="$d" TMPDIR="$d" CARGO_HOME="$d/.cargo" CARGO_NET_OFFLINE=true RUSTUP_HOME=/usr/local/rustup \
         LANG=C.UTF-8 /bin/bash -euc 'cd "$HOME"; cargo new --vcs none --quiet smoke; cd smoke; \
           cargo build --release --offline --quiet; ./target/release/smoke; \
           printf "#include <cstdio>\nint main() { std::puts(\"ok\"); }\n" > s.cpp; \
           g++ -std=c++20 -O2 s.cpp -o s; ./s; python3 -I -c "import json; print(json.dumps(1))"' \
    && rm -rf "$d"
COPY app/ /app/
COPY --from=vocab /out/ /app/vocab/
COPY handoff/handoff /usr/local/lib/ssm-handoff/handoff
RUN chown -R root:root /app /usr/local/lib/ssm-handoff /var/lib/ssm-handoff \
    && chmod -R a+rX,go-w /app \
    && chown -R dev:dev /home/dev /app/engine \
    && chmod 0755 /var/lib/ssm-handoff \
    && chmod 0700 /usr/local/lib/ssm-handoff /usr/local/lib/ssm-handoff/handoff \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

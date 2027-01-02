# The separate machine that builds and scores the submitted engine. It holds the same toolchains as the
# working machine, the same public vocabularies, the scoring program, and the recorded sessions, which are
# made while this image is built: the schemas, the in-house vocabularies and every session come from the
# secret in private/, and every mask is recorded with the reference engine and spot-checked against an
# independent validator.
ARG RUST_IMAGE=rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578

# One package layer for every stage, so the recording and the scoring run the same Python.
FROM ${RUST_IMAGE} AS base
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
         python3 g++ procps util-linux curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# The three public vocabularies, converted from their published tokenizer files (Apache-2.0), pinned by
# revision and digest; every fetch is retried.
FROM base AS vocab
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
COPY convert_vocab.py /src/convert.py
RUN mkdir /out \
    && python3 -I /src/convert.py qwen3 /src/qwen3.json /out/qwen3.vocab \
    && python3 -I /src/convert.py o200k /src/o200k.json /out/o200k.vocab \
    && python3 -I /src/convert.py tekken /src/tekken.json /out/tekken.vocab \
    && printf '%s  %s\n' \
         f5a9d2a24aba88f71c7d071722af4452960add72ed050d6d4fe3bbebf8acb481 /out/qwen3.vocab \
         71ac9ae993c9be2e495b24ff84017f0aca3461787aa96258e02593dd66b5595d /out/o200k.vocab \
         a7380dc2ebeec84dd48c7b3880b29a841623241b81627a3a597c60eb7fc165e7 /out/tekken.vocab | sha256sum -c -

# The recorded sessions (private/record.py): every family's schemas, two vocabulary pairs each, four
# sessions per pair, and the near-miss twin of every schema that must be refused; engine-current replays
# every session to find where it first goes wrong. The recording is deterministic (a fixed hash seed,
# results in candidate order; the number of parallel workers changes only its speed), fails on its own
# gates (every family full, F11's split kept, few witness failures), and prints the SHA-256 of what it
# wrote. A quarter of the sessions are then replayed through the reference's own `serve` with the scoring
# program's session code (private/replay.py), so a truth that only the in-process path produces fails here.
# The reference engine arrives as an archive (private/ssm.tar.gz) and is unpacked only in this stage; the
# scoring image holds what the recording wrote, never the reference.
FROM base AS record
COPY --from=vocab /out/ /opt/ssm-vocab/
COPY private/ /record/private/
COPY verify.py /record/verify.py
RUN cd /record/private \
    && tar -xzf ssm.tar.gz && rm ssm.tar.gz && test -f ssm/engine.py \
    && w=$(nproc) && if [ "$w" -gt 8 ]; then w=8; fi \
    && PYTHONHASHSEED=0 python3 -s -P -B record.py secret /opt/ssm-vocab /record/out /record/private/shipped \
         --workers "$w" \
    && (cd /record/out && sha256sum -c SHA256SUMS) \
    && PYTHONHASHSEED=0 python3 -s -P -B replay.py /record/out /opt/ssm-vocab /record/verify.py 0.25

# The scoring machine. Root runs programs by name from its PATH while it scores and after (it runs `tar` on
# the output folder), so no directory on that PATH, nothing in one and none of their parents may be
# writable by another user; the Rust image's toolchain folders are closed for that, exactly as on the
# working machine. The engine is built as the unprivileged user `engine` and served as `engine1` to
# `engine16` (one per serving core); none of them has a home or owns anything in the image. A small Rust
# crate, a C++ file and a Python line are built and run as `engine`, offline, the way the scoring program
# builds an engine, so a toolchain that only works for root fails here and not at scoring.
FROM base
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for u in engine $(seq -f 'engine%g' 1 16); do \
         useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u"; \
       done \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && for b in /usr/bin/prlimit /usr/bin/taskset /usr/bin/ipcrm /usr/bin/pkill /usr/sbin/runuser; do \
         test -x "$b" || { echo "missing $b" >&2; exit 1; }; \
       done \
    && d=$(mktemp -d) && chown engine:engine "$d" \
    && runuser -u engine -- env -i PATH=/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin \
         HOME="$d" TMPDIR="$d" CARGO_HOME="$d/.cargo" CARGO_NET_OFFLINE=true RUSTUP_HOME=/usr/local/rustup \
         LANG=C.UTF-8 /bin/bash -euc 'cd "$HOME"; cargo new --vcs none --quiet smoke; cd smoke; \
           cargo build --release --offline --quiet; ./target/release/smoke; \
           printf "#include <cstdio>\nint main() { std::puts(\"ok\"); }\n" > s.cpp; \
           g++ -std=c++20 -O2 s.cpp -o s; ./s; python3 -I -c "import json; print(json.dumps(1))"' \
    && rm -rf "$d" \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY --from=vocab /out/ /opt/ssm-vocab/
COPY vocab-license/ /opt/ssm-vocab/
COPY test.sh verify.py /tests/
COPY --from=record /record/out/pairs.jsonl /record/out/inhouse.vocab /record/out/inhouse2.vocab \
     /record/out/inhouse3.vocab /record/out/audit.json /record/out/SHA256SUMS /tests/private/
COPY --from=record /record/out/schemas/ /tests/private/schemas/
RUN mkdir -p /app /logs/verifier /var/lib/ssm-handoff/out \
    && (cd /tests/private && sha256sum -c SHA256SUMS) \
    && python3 -I -c 'import json, sys; a = json.load(open("/tests/private/audit.json")); \
bad = ["%s %s %s" % (f, s, v) for f, x in a.items() for s, v in x["streams"].items() if v[0] < v[1]]; \
sys.exit("recording short: %s" % bad if bad else 0)' \
    && chown -R root:root /tests /opt/ssm-vocab \
    && chmod -R go-rwx /tests \
    && chmod -R a+rX,go-w /opt/ssm-vocab \
    && chmod 0700 /tests/test.sh \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock ! -path /dev/shm -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi \
    && owned=$(for u in engine $(seq -f 'engine%g' 1 16); do find / -xdev -user "$u" -print; done) \
    && if [ -n "$owned" ]; then echo "owned by an engine user: $owned" >&2; exit 1; fi
WORKDIR /

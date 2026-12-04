# The separate image that checks a delivered /app/rebuild. It has the working machine's toolchains,
# python3, the checking program, and the private projects with their expected reports, recorded
# while this image is built from Roc 0.1.0's official linux x86_64 release archive (checked against
# its published digest). The release build stays in the recording stage: the checking machine has
# no Roc build, only the digests the copy scan looks for (reference.json).
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# Expected reports: every private project checked three times by the release build (record.py).
# The expected reports must be exactly those this version was made with: their digest is checked.
FROM ${BASE_IMAGE} AS record
ARG RECORD_JOBS=4
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:40f3e43f762dbf18597201739a6f645badcd05edbf9ea353805c5453a9336cfd \
    https://github.com/roc-lang/roc/releases/download/0.1.0/roc-linux_x86_64-0.1.0.tar.gz \
    /record/roc-linux_x86_64-0.1.0.tar.gz
RUN set -eu; \
    cd /record; \
    mkdir unpacked; tar -xzf roc-linux_x86_64-0.1.0.tar.gz -C unpacked --no-same-owner --no-same-permissions; \
    bin=$(find unpacked -type f -name roc); \
    if [ "$(printf '%s\n' "$bin" | wc -l)" != 1 ]; then echo "expected one roc executable" >&2; exit 1; fi; \
    install -m 0755 "$bin" /record/roc; \
    /record/roc version | grep -q '0\.1\.0'; \
    rm -rf unpacked roc-linux_x86_64-0.1.0.tar.gz
COPY record.py /record/record.py
COPY roccheck/ /record/roccheck/
COPY private/cases.jsonl /record/private/cases.jsonl
RUN useradd --system --create-home --shell /usr/sbin/nologin recorder \
    && mkdir /record/out && chown recorder /record/out
USER recorder
RUN python3 -I -B /record/record.py /record/roc /record/private/cases.jsonl /record/out "${RECORD_JOBS}"
RUN echo "b12ed5ce4756786ffa718c2e1065008f7929c8aec316648e3cdaac4a1fae7cca  /record/out/gold.json" | sha256sum -c -
USER root

# The checking machine. Root runs programs by name from its PATH while the check works and after
# it, so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user; the Rust image's toolchain folders are closed here and checked. The delivered
# program runs as one of four unprivileged users that own nothing in the image, each with a group
# of its own (a run's folders are open to that group alone); the last step checks that nothing on
# the disk is writable by every user but the shared temporary folders.
FROM ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for tool in unshare setpriv prlimit ipcrm; do command -v "$tool" > /dev/null || { echo "missing $tool" >&2; exit 1; }; done \
    && prlimit --data=1073741824:1073741824 -- true \
    && for u in rc-run1 rc-run2 rc-run3 rc-run4; do \
      useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u"; \
    done \
    && test "$(for u in rc-run1 rc-run2 rc-run3 rc-run4; do id -g "$u"; done | sort -u | grep -vx 0 | wc -l)" = 4 \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY test.sh verify.py /tests/
COPY roccheck/ /tests/roccheck/
COPY --from=record /record/out/gold.json /record/out/timing.json /record/out/reference.json /tests/private/
RUN mkdir -p /app/rebuild /logs/verifier \
    && mkdir -p -m 0700 /var/lib/rebuild-pack /var/lib/rebuild-pack/out \
    && chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /

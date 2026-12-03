# The checking machine, built apart from the working machine. It holds the same base image and
# toolchains as the working machine, the checking program, and the private streams with their
# recorded output (private/, made by the recording job in record/). Nothing is fetched here but the
# system packages, and no AV2 or AV1 encoder or decoder is installed.
#
# Root runs programs by name from its PATH while the check works and after it, so no directory on that
# PATH, nothing in one and none of their parents may be writable by another user: the Rust image leaves
# its toolchain writable by everyone, and here all of it is closed. The last steps check that the
# recorded set passed its gates, that no file on the disk outside the shared temporary folders is
# writable by every user, and that no AV2 or AV1 codec is installed.
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

FROM ${RUST_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 clang g++ make cmake perl \
    && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for u in builder run1 run2 run3 run4; do \
      useradd --system --no-create-home --shell /usr/sbin/nologin "$u"; done \
    && rm -rf /usr/local/cargo/registry /usr/local/cargo/git \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY test.sh verify.py procs.py scoring.py /tests/
COPY private/streams/ /tests/private/streams/
COPY private/gold.json private/meta.json /tests/private/
RUN mkdir -p /app/decoder /var/lib/fsmaint/out /logs/verifier \
    && python3 -I -c "import json, sys; m = json.load(open('/tests/private/meta.json')); \
         g = json.load(open('/tests/private/gold.json'))['streams']; \
         sys.exit(0 if m.get('gates_passed') is True and len(g) == 270 else 'the recorded set did not pass')" \
    && chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && found=$(find / -xdev \( -name 'avmenc*' -o -name 'avmdec*' -o -name 'dav2d' \
           -o -name 'libavm*' -o -name 'libdav2d*' -o -name 'libaom*' -o -name 'libdav1d*' -o -name 'ffmpeg*' \
           -o -name 'libavcodec*' \) -print) \
    && if [ -n "$found" ]; then echo "a codec is installed: $found" >&2; exit 1; fi \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /

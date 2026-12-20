# The checking machine: the same Python base as the working machine (so a Python, C or Rust
# program built there runs here on the same glibc and interpreter), eight unprivileged lane users
# that run the submitted program, and the sessions with the controller's reference responses.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for i in 1 2 3 4 5 6 7 8; do \
      useradd --system --no-create-home --shell /usr/sbin/nologin "emu$i"; \
    done \
    && test -x /usr/bin/setpriv && test -x /usr/bin/prlimit \
    && mkdir -p /app/emu /logs/verifier /var/lib/rig-report /var/tmp/emu \
    && chmod 0711 /var/tmp/emu
COPY . /tests/
# Root runs programs by name from its PATH while the check works and after it, so no directory on
# that PATH, nothing in one and none of their parents may be writable by another user. The lane
# check program is root-owned and read-only for everyone else.
RUN cp /tests/lane-check /usr/local/lib/lane-check \
    && test -f /tests/test.sh && test -f /tests/verify.py && test -d /tests/verifier \
    && test -f /tests/private/sessions.jsonl.xz \
    && chown -R root:root /tests /usr/local/lib/lane-check \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests /tests/private /tests/test.sh \
    && chmod 0755 /usr/local/lib/lane-check \
    && printf 'a\nb\n' | /usr/local/lib/lane-check | grep -c '^OK$' | grep -qx 2 \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

# The checking machine: the same Python 3.12 as the working machine (its sqlite3 module included), the checking
# program and the private organisation timelines with the answers they expect. The submitted service runs here as
# `nobody`; root runs the check. Nothing is installed: setpriv, prlimit and chmod come with the base image, and there
# is no procps here or on the working machine. /var/lib/fsmaint/out receives the collect step's record.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/cases.json.gz /tests/private/cases.json.gz
# Root runs programs by name from its PATH while the check works and after it, so no directory on that PATH, nothing
# in one and none of their parents may be writable by another user.
RUN mkdir -p /app/server /var/lib/fsmaint/out /logs/verifier /work \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && test -x /usr/bin/setpriv && test -x /usr/bin/prlimit && test -x /usr/bin/chmod \
    && /usr/bin/setpriv --version && /usr/bin/prlimit --version \
    && setpriv --reuid nobody --regid nogroup --clear-groups sh -c 'cd / && python3 -c "import sqlite3, http.server"' \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

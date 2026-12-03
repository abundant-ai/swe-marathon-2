# The checking machine: the same Python 3.12 as the working machine, the checking program and the private sessions
# with the answers they expect. The submitted service runs here as `nobody`; root runs the check.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# procps gives the kill program that ends every process of the server's user in one call; setpriv, prlimit and ipcrm
# come with the base image's util-linux.
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/sessions.json.gz /tests/private/sessions.json.gz
# Root runs programs by name from its PATH while the check works and after it, so no directory on that PATH, nothing
# in one and none of their parents may be writable by another user. `env` runs each program from PATH, never a shell
# built-in of the same name.
RUN mkdir -p /app /logs/verifier /work \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && env kill -l > /dev/null && env ipcrm --version && env setpriv --version && env prlimit --version \
    && setpriv --reuid nobody --regid nogroup --clear-groups sh -c 'cd / && python3 -c "import sqlite3, http.server"' \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

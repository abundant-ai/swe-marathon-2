# The working machine: Python 3.12 with its standard library only, the lending core's API reference and servicing
# manual in /app/docs, recorded exchanges in /app/examples, and an empty /app/server for the new service.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# procps gives the collect step its kill, pgrep and pkill.
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*
# One user may run at most 16,384 processes, so a fork storm cannot fill the process table before the work is
# collected; su sessions apply the limit when pam_limits is present and start without it when it is not.
RUN mkdir -p /etc/security/limits.d \
    && printf 'dev soft nproc 16384\ndev hard nproc 16384\n' > /etc/security/limits.d/90-nproc.conf \
    && if [ -f /etc/pam.d/su ]; then \
        sed -i 's/^\(session[[:space:]]*\)required\([[:space:]]*pam_limits\.so\)/\1optional\2/' /etc/pam.d/su \
        && { grep -Eq '^session[[:space:]]+optional[[:space:]]+pam_limits\.so' /etc/pam.d/su \
             || echo 'session optional pam_limits.so' >> /etc/pam.d/su; }; \
    fi
RUN useradd --uid 10001 --create-home --shell /bin/bash dev
COPY docs/ /app/docs/
COPY examples/ /app/examples/
COPY fsmaint-reserve fsmaint-sweep /usr/local/sbin/
# Root runs programs by name from its PATH after the work ends, so no directory on that PATH, nothing in one and none
# of their parents may be writable by another user; the last step checks it.
RUN mkdir -p /app/server \
    && chown root:root /app /app/server && chmod 1777 /app && chmod 0777 /app/server \
    && chown -R root:root /app/docs /app/examples && chmod -R a+rX,go-w /app/docs /app/examples \
    && chown root:root /usr/local/sbin/fsmaint-reserve /usr/local/sbin/fsmaint-sweep \
    && chmod 0700 /usr/local/sbin/fsmaint-reserve /usr/local/sbin/fsmaint-sweep \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && env kill -l > /dev/null && env pgrep -V && env pkill -V && env setpriv --version \
    && setpriv --reuid dev --regid dev --clear-groups sh -c 'cd / && python3 -c "import sqlite3, http.server, decimal"'
WORKDIR /app

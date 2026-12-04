# The working machine: Python 3.12 with its standard library only, the API reference and the staging copy's guide in
# /app/docs, recorded exchanges in /app/examples, an empty /app/server for the new service, and the staging copy of the
# current billing core, which runs under its own user and answers only at 127.0.0.1:9000.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ENV PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# Nothing is installed: setpriv, prlimit, flock and setsid come with the base image's util-linux, and the set-up and
# collect steps read /proc with Python instead of procps (the machine that runs the service has no procps either).
# One user may run at most 16,384 processes, so a fork storm cannot fill the process table before the work is
# collected; su sessions apply the limit when pam_limits is present and start without it when it is not.
RUN mkdir -p /etc/security/limits.d \
    && printf 'dev soft nproc 16384\ndev hard nproc 16384\n' > /etc/security/limits.d/90-nproc.conf \
    && if [ -f /etc/pam.d/su ]; then \
        sed -i 's/^\(session[[:space:]]*\)required\([[:space:]]*pam_limits\.so\)/\1optional\2/' /etc/pam.d/su \
        && { grep -Eq '^session[[:space:]]+optional[[:space:]]+pam_limits\.so' /etc/pam.d/su \
             || echo 'session optional pam_limits.so' >> /etc/pam.d/su; }; \
    fi
RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
    && useradd --uid 10002 --system --no-create-home --shell /usr/sbin/nologin mhstage
COPY staging/ /opt/mhstage/app/
COPY docs/ /app/docs/
COPY examples/ /app/examples/
COPY fsmaint-reserve fsmaint-sweep session-setup staging-supervisor /usr/local/sbin/
# Root runs programs by name from its PATH after the work ends, so no directory on that PATH, nothing in one and none
# of their parents may be writable by another user; the last step checks it, and that dev cannot read the staging
# copy's files or its quota.
RUN mkdir -p /app/server /var/lib/mhstage \
    && chown root:root /app /app/server && chmod 1777 /app && chmod 0777 /app/server \
    && chown -R root:root /app/docs /app/examples && chmod -R a+rX,go-w /app/docs /app/examples \
    && test -z "$(find /opt/mhstage -name '*.py' -print -quit)" \
    && test ! -e /opt/mhstage/app/meterhouse/server.pyc && test ! -e /opt/mhstage/app/meterhouse/__main__.pyc \
    && chown -R mhstage:mhstage /opt/mhstage /var/lib/mhstage && chmod -R go-rwx /opt/mhstage /var/lib/mhstage \
    && chown root:root /opt && chmod 0755 /opt \
    && for f in fsmaint-reserve fsmaint-sweep session-setup staging-supervisor; do \
        chown root:root "/usr/local/sbin/$f" && chmod 0700 "/usr/local/sbin/$f"; done \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && env setpriv --version && env prlimit --version && env flock --version && env setsid --version \
    && test -x /usr/bin/tar && test -x /usr/bin/timeout && test -x /usr/bin/find \
    && setpriv --reuid dev --regid dev --clear-groups sh -c 'cd / && python3 -c "import sqlite3, http.server, decimal" \
        && ! ls /opt/mhstage >/dev/null 2>&1 && ! ls /var/lib/mhstage >/dev/null 2>&1' \
    && setpriv --reuid mhstage --regid mhstage --clear-groups sh -c \
        'cd /opt/mhstage/app && PYTHONPATH=/opt/mhstage/app python3 -s -c "import meterhouse.staging"'
WORKDIR /app

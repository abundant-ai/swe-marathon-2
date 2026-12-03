# The working machine: Python 3.12 with its standard library, the account graph service in /app
# (with the record-keeping guide and the request reference in /app/docs), last night's export with
# tonight's change feed, the checked answers and the corrected graph in /data/current, and the
# users' reports in /data/tickets.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 LANG=C.UTF-8 LC_ALL=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 -s /bin/bash dev

COPY app /app
COPY data/current /data/current
COPY tickets /data/tickets
COPY ops/acct-collect /usr/local/sbin/acct-collect

# Root runs programs by name after the work ends (it copies /app out), so nothing on its PATH, and
# no parent of a PATH directory, may be writable by another user; the last step checks it. The one
# exception is the `acctgraph` name, a link to the service, which root never runs.
RUN chown -R dev:dev /app && chmod 0755 /app/bin/acctgraph \
 && chown -R root:root /data && chmod -R a+rX,go-w /data \
 && chmod 0700 /usr/local/sbin/acct-collect \
 && ln -sf /app/bin/acctgraph /usr/local/bin/acctgraph \
 && mkdir -p /var/lib/acct-collect && chmod 0700 /var/lib/acct-collect \
 && chmod -R go-w /usr/local /usr/bin /usr/sbin /bin /sbin /opt \
 && find / -xdev -type d -perm -0002 ! -path '/tmp' ! -path '/var/tmp' ! -path '/proc/*' ! -path '/sys/*' -exec chmod o-w {} + \
 && bad=$(for d in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) ! -name acctgraph -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
 && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi

ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /app

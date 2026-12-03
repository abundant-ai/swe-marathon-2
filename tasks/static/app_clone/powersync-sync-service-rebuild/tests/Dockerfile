# The separate checking machine. It holds the same runtimes and offline package set as the work
# machine (Postgres 17.11's server tools, Node.js 22, Python 3.11 and /opt/kit), the checking
# program, the private cases, and their expected results, recorded while this image is built by
# running PowerSync Service 1.29.1 (the published image, by digest) on every case. The service
# itself is not kept in this image.
ARG PG_IMAGE=postgres:17.11-bookworm@sha256:73bedc9eaa0121b92b9b26bb52e5141b3f6f37479c7ef913c0160455763ca80a
ARG NODE_IMAGE=node:22.23.4-bookworm-slim@sha256:aaa4b5baf1ecff3b283486bb1f90405cdda225a3e6f79660d2c559fa510a7292
ARG REF_IMAGE=journeyapps/powersync-service:1.29.1@sha256:edb36b192fc773805bd1314630e0d2d129a037e13dc22c004c641603e68f8354

FROM ${REF_IMAGE} AS reference

FROM ${NODE_IMAGE} AS node

FROM ${PG_IMAGE} AS base
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/postgresql/17/bin
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        python3 python3-venv ca-certificates procps util-linux git less jq sqlite3 file \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && node --version && npm --version
COPY kit/ /opt/kit-src/
RUN python3 -m venv /opt/kit/py \
    && /opt/kit/py/bin/pip install --no-cache-dir --no-deps --require-hashes -r /opt/kit-src/requirements.txt \
    && mkdir -p /opt/kit/node \
    && cp /opt/kit-src/package.json /opt/kit-src/package-lock.json /opt/kit/node/ \
    && cd /opt/kit/node && npm ci --ignore-scripts --no-audit --no-fund \
    && rm -rf /opt/kit-src /root/.npm \
    && chmod -R a+rX,go-w /opt/kit

# Expected results: every private case run on PowerSync 1.29.1 at least twice, the way the check
# runs it; every distinct answer is kept, and the build stops when a family keeps too few cases.
FROM base AS record
RUN for i in 0 1 2 3; do \
        useradd --system --uid "$((10010 + i))" --no-create-home --shell /usr/sbin/nologin "psref$i"; \
    done
COPY --from=reference / /opt/psref/rootfs/
COPY fieldline-ref /opt/psref/fieldline-ref
COPY harness/ /record/harness/
COPY record.py /record/record.py
COPY private/cases.json /record/private/cases.json
RUN chmod -R a+rX /opt/psref && chmod 0755 /opt/psref/fieldline-ref \
    && mkdir -p /var/lib/flrecord && chmod 0711 /var/lib/flrecord \
    && FL_RECORD_LANES=4 /opt/kit/py/bin/python -I -B /record/record.py /record/private/cases.json \
        /record/gold.json /record/gold-meta.json

# The checking machine. The service under check runs as one of four unprivileged accounts; the
# check, its cases and results belong to root alone. No directory on root's PATH (nor any of its
# parents) is writable by another account.
FROM base
RUN for i in 0 1 2 3; do \
        useradd --uid "$((20000 + i))" --no-create-home --shell /usr/sbin/nologin "fl$i"; \
    done
COPY test.sh verify.py score.py /tests/
COPY harness/ /tests/harness/
COPY private/cases.json /tests/private/cases.json
COPY --from=record /record/gold.json /record/gold-meta.json /tests/private/
RUN mkdir -p /app /logs/verifier /var/lib/fsmaint/out /var/lib/flgrade \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod 0711 /var/lib/flgrade \
    && chmod 0755 /var/run/postgresql \
    && find / -xdev \( -perm -4000 -o -perm -2000 \) -type f -exec chmod ug-s {} + \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print 2>/dev/null; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on PATH: $bad" >&2; exit 1; fi \
    && /opt/kit/py/bin/python -I -c "import json; m = json.load(open('/tests/private/gold-meta.json')); print(m['counts'])"
WORKDIR /
ENTRYPOINT []
CMD ["sleep", "infinity"]

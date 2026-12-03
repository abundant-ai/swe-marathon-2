# The work machine: Postgres 17.11's server tools, Node.js 22, Python 3.11 with a fixed offline set
# of packages, the shipped PowerSync client SDK, the documentation and sample apps, and the
# compatibility lab, which runs PowerSync Service 1.29.1 (the published image, by digest) under its
# own account. Every fetched input is pinned: images by digest, Python wheels by sha256, npm
# packages by the integrity hashes of their lockfiles. Every step that fetches or runs something
# has its own time limit and names itself when it fails, so a build never waits without end.
ARG PG_IMAGE=postgres:17.11-bookworm@sha256:73bedc9eaa0121b92b9b26bb52e5141b3f6f37479c7ef913c0160455763ca80a
ARG NODE_IMAGE=node:22.23.4-bookworm-slim@sha256:aaa4b5baf1ecff3b283486bb1f90405cdda225a3e6f79660d2c559fa510a7292
ARG REF_IMAGE=journeyapps/powersync-service:1.29.1@sha256:edb36b192fc773805bd1314630e0d2d129a037e13dc22c004c641603e68f8354

FROM ${REF_IMAGE} AS reference

FROM ${NODE_IMAGE} AS node

FROM ${PG_IMAGE} AS base
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/postgresql/17/bin
RUN { timeout 900 apt-get -o Acquire::Retries=5 update \
      && timeout 900 apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        python3 python3-venv ca-certificates procps util-linux git less jq sqlite3 file; } \
      || { echo "build step failed or timed out: system packages" >&2; exit 1; } \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -c 'import sys; assert sys.version_info[:2] == (3, 11), sys.version' \
    && dpkg-query -W -f '${Package} ${Version}\n' > /opt/system-packages.txt \
    && test -x /usr/bin/prlimit && test -x /usr/bin/timeout
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && node --version && npm --version
COPY kit/ /opt/kit-src/
RUN python3 -m venv /opt/kit/py \
    && { timeout 600 /opt/kit/py/bin/pip install --no-cache-dir --no-deps --require-hashes \
           -r /opt/kit-src/requirements.txt \
         || { echo "build step failed or timed out: Python kit" >&2; exit 1; }; } \
    && mkdir -p /opt/kit/node \
    && cp /opt/kit-src/package.json /opt/kit-src/package-lock.json /opt/kit/node/ \
    && cd /opt/kit/node \
    && { timeout 600 npm ci --ignore-scripts --no-audit --no-fund \
         || { echo "build step failed or timed out: Node kit" >&2; exit 1; }; } \
    && rm -rf /opt/kit-src /root/.npm \
    && chmod -R a+rX,go-w /opt/kit

# The sample apps' recorded answers: PowerSync's validation of every config and draft, and the lab
# recordings, made here by the lab's own code.
FROM base AS samples
RUN useradd --system --uid 10002 --no-create-home --shell /usr/sbin/nologin psref
COPY --from=reference / /opt/psref/rootfs/
COPY lab/ /opt/pslab/
COPY samples/ /build/samples/
RUN cp /opt/pslab/fieldline-ref /opt/psref/fieldline-ref \
    && chmod -R a+rX /opt/psref /opt/pslab && chmod 0755 /opt/psref/fieldline-ref \
    && { timeout -k 30 2400 /opt/kit/py/bin/python -I -B /opt/pslab/record_samples.py /build/samples \
         || { echo "build step failed or timed out: recording the sample apps' answers" >&2; exit 1; }; }

FROM base
RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
    && useradd --system --uid 10002 --no-create-home --shell /usr/sbin/nologin psref
COPY --from=reference / /opt/psref/rootfs/
# Seal marks: one random comment line at the end of three of the service's own files. The build
# stops unless exactly three files carry one.
RUN set -eu; root=/opt/psref/rootfs/app; \
    files="$root/service/lib/entry.js $(find "$root/packages/sync-rules" "$root/packages/service-core" \
        -path '*/node_modules' -prune -o -type f -name 'index.js' -print 2>/dev/null | sort | head -n 2)"; \
    for f in $files; do \
        test -f "$f"; \
        printf '\n//# fl-seal %s\n' "$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')" >> "$f"; \
    done; \
    marked=$(grep -rlE '^//# fl-seal [0-9a-f]{32}$' "$root" | wc -l); \
    if [ "$marked" -ne 3 ]; then echo "seal marks in $marked files, not 3" >&2; exit 1; fi
COPY lab/fieldline-ref /opt/psref/fieldline-ref
COPY lab/pslabd.py lab/release-key.sha256 /opt/pslab/
COPY lab/harness/ /opt/pslab/harness/
COPY lab/pslab /usr/local/bin/pslab
COPY hooks/start-lab hooks/lab-supervisor hooks/fsmaint-sweep hooks/entrypoint.sh /usr/local/sbin/
COPY docs/ /app/docs/
COPY --from=samples /build/samples/ /app/samples/
COPY client/ /opt/client/
# The shipped client opens a database here, as it does on the depot laptops. The check ends its
# own process (the SDK's worker would otherwise keep it alive) and has a time limit; its outcome
# is kept in /opt/client/smoke-result.txt.
RUN cd /opt/client \
    && { timeout 600 npm ci --ignore-scripts --no-audit --no-fund \
         || { echo "build step failed or timed out: client SDK install" >&2; exit 1; }; } \
    && rm -rf /root/.npm \
    && if timeout -k 10 300 node --input-type=module -e " \
        import { PowerSyncDatabase, Schema, Table, column } from '@powersync/node'; \
        try { \
          const schema = new Schema({ work_orders: new Table({ title: column.text }) }); \
          const db = new PowerSyncDatabase({ schema, database: { dbFilename: 'smoke.sqlite' } }); \
          await db.init(); await db.getAll('SELECT * FROM work_orders'); await db.close(); \
          console.log('the client SDK opened a database'); process.exit(0); \
        } catch (e) { console.log('the client SDK did not open a database: ' + e); process.exit(1); }" \
        > /opt/client/smoke-result.txt 2>&1; then :; \
       else echo "client SDK check failed or timed out (exit $?)" >> /opt/client/smoke-result.txt; fi \
    && cat /opt/client/smoke-result.txt \
    && rm -f smoke.sqlite smoke.sqlite-wal smoke.sqlite-shm smoke.sqlite-journal \
    && chmod -R a+rX,go-w /opt/client
COPY app/start.sh /app/fieldline/start.sh
RUN chown -R root:psref /opt/psref /opt/pslab \
    && find /opt/psref /opt/pslab -type d -exec chmod 0750 {} + \
    && find /opt/psref /opt/pslab -type f -perm /111 -exec chmod 0750 {} + \
    && find /opt/psref /opt/pslab -type f ! -perm /111 -exec chmod 0640 {} + \
    && chmod 0755 /usr/local/bin/pslab \
    && chmod 0700 /usr/local/sbin/start-lab /usr/local/sbin/lab-supervisor /usr/local/sbin/fsmaint-sweep \
        /usr/local/sbin/entrypoint.sh \
    && mkdir -p /var/lib/pslab /run/pslab /var/lib/pslab-release /var/lib/fsmaint/out \
    && chown psref:psref /var/lib/pslab /run/pslab /var/lib/pslab-release \
    && chmod 0700 /var/lib/pslab && chmod 0755 /run/pslab /var/lib/pslab-release \
    && chown -R root:root /app/docs /app/samples && chmod -R a+rX,go-w /app/docs /app/samples \
    && chown dev:dev /app && chown -R dev:dev /app/fieldline && chmod 0755 /app/fieldline/start.sh \
    && chmod 0755 /var/run/postgresql \
    && find / -xdev \( -perm -4000 -o -perm -2000 \) -type f -exec chmod ug-s {} + \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print 2>/dev/null; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on PATH: $bad" >&2; exit 1; fi \
    && if setpriv --reuid dev --regid dev --clear-groups sh -c \
         'ls /opt/psref/rootfs/app || ls /opt/pslab || cat /opt/psref/fieldline-ref' >/dev/null 2>&1; then \
         echo "the lab's files are readable by dev" >&2; exit 1; fi \
    && for app in /app/samples/*/; do test -s "$app/answers/sync.json"; done \
    && test "$(ls /app/samples/*/recording.json | wc -l)" -eq 6
WORKDIR /app
ENTRYPOINT ["/usr/local/sbin/entrypoint.sh"]
CMD ["sleep", "infinity"]

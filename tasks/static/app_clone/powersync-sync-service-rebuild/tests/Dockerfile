# The separate checking machine. It holds the same runtimes and offline package set as the work
# machine (Postgres 17.11's server tools, Node.js 22, Python 3.11 and /opt/kit), the shipped client
# SDK, the checking program, the private cases and their expected results. The expected results
# are recorded files (see verify.py); no reference service is in this image. Every file under
# private/ must match private.sha256, so every build of this image checks against the same bytes.
ARG PG_IMAGE=postgres:17.11-bookworm@sha256:73bedc9eaa0121b92b9b26bb52e5141b3f6f37479c7ef913c0160455763ca80a
ARG NODE_IMAGE=node:22.23.4-bookworm-slim@sha256:aaa4b5baf1ecff3b283486bb1f90405cdda225a3e6f79660d2c559fa510a7292

FROM ${NODE_IMAGE} AS node

FROM ${PG_IMAGE}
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
# The client SDK, as on the work machine, and the small program that reads what it holds. The
# smoke check ends its own process (the SDK's worker would otherwise keep it alive) and has a time
# limit; its outcome is kept in /opt/client/smoke-result.txt for the check's notes.
COPY client/package.json client/package-lock.json client/sdk_state.mjs /opt/client/
RUN cd /opt/client \
    && { timeout 600 npm ci --ignore-scripts --no-audit --no-fund \
         || { echo "build step failed or timed out: client SDK install" >&2; exit 1; }; } \
    && rm -rf /root/.npm \
    && if timeout -k 10 300 node --input-type=module -e " \
        import { PowerSyncDatabase, Schema } from '@powersync/node'; \
        try { \
          const db = new PowerSyncDatabase({ schema: new Schema({}), database: { dbFilename: 'smoke.sqlite' } }); \
          await db.init(); await db.getAll('SELECT * FROM ps_untyped'); await db.close(); \
          console.log('the client SDK opened a database'); process.exit(0); \
        } catch (e) { console.log('the client SDK did not open a database: ' + e); process.exit(1); }" \
        > /opt/client/smoke-result.txt 2>&1; then :; \
       else echo "client SDK check failed or timed out (exit $?)" >> /opt/client/smoke-result.txt; fi \
    && cat /opt/client/smoke-result.txt \
    && rm -f smoke.sqlite smoke.sqlite-wal smoke.sqlite-shm smoke.sqlite-journal \
    && chmod -R a+rX,go-w /opt/client

# The service under check runs as one of four unprivileged accounts; the check, its cases and
# results belong to root alone. No directory on root's PATH (nor any of its parents) is writable
# by another account.
RUN for i in 0 1 2 3; do \
        useradd --uid "$((20000 + i))" --no-create-home --shell /usr/sbin/nologin "fl$i"; \
    done
COPY test.sh verify.py score.py private.sha256 /tests/
COPY harness/ /tests/harness/
COPY private/ /tests/private/
RUN mkdir -p /app /logs/verifier /var/lib/fsmaint/out /var/lib/flgrade \
    && cd /tests/private && sha256sum -c --strict /tests/private.sha256 \
    && ls -A /tests/private | sort > /tmp/have && cut -c67- /tests/private.sha256 | sort > /tmp/want \
    && if ! cmp -s /tmp/have /tmp/want; then echo "private/ holds files private.sha256 does not list" >&2; exit 1; fi \
    && rm -f /tmp/have /tmp/want \
    && if [ -e record-pass ]; then test ! -e gold.json; \
       else test -s gold.json && test -s limits.json; fi \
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
    && if [ -n "$bad" ]; then echo "writable by others on PATH: $bad" >&2; exit 1; fi
WORKDIR /
ENTRYPOINT []
CMD ["sleep", "infinity"]

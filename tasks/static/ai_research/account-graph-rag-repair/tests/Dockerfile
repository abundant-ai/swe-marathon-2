# The checking machine: the same Python as the working machine, the export, change feeds and
# request files the session is run on (root's only until each command is given its input), the
# expected answers, graph and survival checks with the unchanged service's results, the code that
# runs the delivered service as the unprivileged user svc under the stated limits, and the code
# that counts the results.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1

RUN useradd -M -d /nonexistent -u 1001 -s /usr/sbin/nologin svc

COPY test.sh grade.py run_service.py score.py /tests/
COPY svc-limits /usr/local/lib/acct-grade/svc-limits
COPY private/anchors.json /tests/private/anchors.json
COPY private/key/ /tests/private/key/
COPY private/served/ /srv/draw/

# Root runs programs by name while it checks and afterwards (it copies the logs out), so nothing on
# its PATH, and no parent of a PATH directory, may be writable by another user; the last steps
# check that and that nothing else on the disk is writable by every user.
RUN test -x /usr/sbin/runuser && test -x /usr/local/bin/python3 && test -x /bin/rm \
 && mkdir -p /app /var/lib/acct-collect /logs/verifier /var/grade \
 && chown -R root:root /srv /tests /usr/local/lib/acct-grade && chmod -R go-rwx /srv/draw /tests && chmod 0700 /srv/draw /tests/test.sh \
 && chmod 0755 /usr/local/lib/acct-grade /usr/local/lib/acct-grade/svc-limits \
 && chmod 0711 /var/grade && chmod 0700 /var/lib/acct-collect \
 && ln -sf /app/bin/acctgraph /usr/local/bin/acctgraph \
 && chmod -R go-w /usr/local /usr/bin /usr/sbin /bin /sbin /opt \
 && find / -xdev -type d -perm -0002 ! -path '/tmp' ! -path '/var/tmp' ! -path '/proc/*' ! -path '/sys/*' -exec chmod o-w {} + \
 && bad=$(for d in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) ! -name acctgraph -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
 && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
 && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path '/proc/*' ! -path '/sys/*' -print) \
 && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi

ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /tests

# The checking machine: the same base system and Python 3.12 with the regex module as the working
# machine, glibc, libstdc++ and the GCC runtime libraries (OpenMP, atomics, quad precision) for
# compiled counters, the account `cand` the counter runs as, the request sample with its expected
# counts, and the checking program. No network.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends libstdc++6 libgcc-s1 libgomp1 libatomic1 libquadmath0 util-linux procps \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:ab4a0c5cd3df4b93841ba4a419a5438b2a4c78a4e418682fc674e3f50d56b857 \
    https://files.pythonhosted.org/packages/46/c2/59c5b6cf4b762d80de04cf60f2d0deba1da2f4172a91c41eaee8933080a8/regex-2026.11.9-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl \
    /tmp/regex-2026.11.9-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
RUN pip install --no-index --no-cache-dir --no-deps /tmp/regex-*.whl && rm /tmp/regex-*.whl

# On this base system this stage counts every request with the vendor's counter and with an
# independent implementation (its own code and tables), compares each count with the expected
# one, checks the rule cases, and compares both implementations on 20,000 fuzzed requests. Any
# difference stops the build.
FROM base AS agree
COPY private/oracle/ /agree/oracle/
COPY private/requests.jsonl private/gold.jsonl /agree/
RUN python3 -I -B /agree/oracle/agree.py /agree/oracle/v2.tables /agree/oracle/twin.tables \
        /agree/requests.jsonl /agree/gold.jsonl > /agree/agreed.json

# Root runs programs by name from its PATH while the check works and after it, so no directory on
# that PATH, nothing in one and none of their parents may be writable by another user; the last
# step checks it, that nothing else on the disk is writable by every user, and that nothing on
# the disk belongs to `cand` (it has no home): the counter can write only in its own temporary
# directory and /dev/shm, the other shared temporary places being closed to it before it runs.
FROM base
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin cand
COPY test.sh verify.py /tests/
COPY private/requests.jsonl private/gold.jsonl /tests/private/
COPY --from=agree /agree/agreed.json /tests/private/agreed.json
RUN set -eu; \
    mkdir -p /app/counter /var/lib/fsmaint/out /logs/verifier /logs/artifacts /work /var/lib/verify; \
    chown -R root:root /tests /work /var/lib/verify; chmod -R go-rwx /tests /work /var/lib/verify; \
    chmod 0700 /tests/test.sh /logs/verifier /logs/artifacts; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
            find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
            p=$(readlink -f "$d"); while [ "$p" != / ]; do \
              find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
              p=$(dirname "$p"); done; \
          done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi; \
    open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock ! -path /dev/shm -print); \
    if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi; \
    find / -xdev \( -user cand -o -group cand \) -exec chown -h root:root {} +; \
    owned=$(find / -xdev \( -user cand -o -group cand \) -print); \
    if [ -n "$owned" ]; then echo "belongs to cand: $owned" >&2; exit 1; fi; \
    for t in /usr/bin/setpriv /usr/bin/prlimit /usr/bin/ipcrm /bin/rm /usr/local/bin/python3; do test -x "$t"; done
WORKDIR /

# The separate checking machine. It has the same Python and DuckDB as the working machine, the graded references
# with their pools of wrong queries and their reference databases (built once from the private key by
# grader/casegen.py and shipped in private/), and the checking program. The submitted program runs here as one of the
# unprivileged users witness0 .. witness15.
FROM python:3.12.15-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704

ADD --checksum=sha256:bc9619ed7d4ffa117b5155d84b44794366bb6635178d78ed5e13a6024845c757 \
    https://files.pythonhosted.org/packages/4c/99/be75c788a492f8d77b7a1cdc1b19939ae7be0007f2028691ad371a1a33ee/duckdb-1.5.6-cp312-cp312-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl \
    /tmp/wheels/duckdb-1.5.6-cp312-cp312-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl

ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN set -eu; \
    pip install --no-index --no-deps --no-compile /tmp/wheels/duckdb-*.whl; \
    rm -rf /tmp/wheels /root/.cache; \
    python3 -c "import duckdb; assert duckdb.__version__ == '1.5.6'"; \
    test -x /usr/bin/taskset; test -x /usr/bin/prlimit; test -x /bin/sh; \
    for i in $(seq 0 15); do useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "witness$i"; done; \
    mkdir -p -m 0711 /var/lib/witness-runs

COPY test.sh /tests/test.sh
COPY grader/ /tests/grader/
COPY private/cases.json private/schemas.json private/gold.json /tests/private/

# The case files must load, and on this machine's DuckDB every reference's databases must be valid, expose every
# member of its pool and no sound rewrite of it.
RUN python3 -I -B /tests/grader/score.py --check-cases /tests/private

# Root runs programs by name from its PATH while the check works and after it (root runs `tar` on the log folder
# afterwards), so no folder on that PATH, nothing in one and none of their parents may be writable by another user.
# The shared temporary folders are closed to the program's users, whose runs write only into their own new folders.
RUN set -eu; \
    mkdir -p /app /logs/verifier /var/lib/witness-collect; \
    chown -R root:root /tests; \
    chmod -R go-rwx /tests; \
    chmod 0700 /tests/test.sh; \
    for d in /tmp /var/tmp /run/lock; do if [ -d "$d" ] && [ ! -L "$d" ]; then chmod 1770 "$d"; fi; done; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi; \
    open=$(find / -xdev -perm -0002 ! -type l -print); \
    if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /

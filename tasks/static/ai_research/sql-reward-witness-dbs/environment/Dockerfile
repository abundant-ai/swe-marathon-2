# The working machine: Python 3.12 with DuckDB 1.5.6 as its only extra package, the DuckDB 1.5 SQL reference, sample
# schemas with their fixtures and reference queries, and the checking tool. The program is written to /app/witness.
FROM python:3.12.15-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704

# DuckDB 1.5.6 from PyPI, checked against PyPI's published SHA-256 (MIT licence).
ADD --checksum=sha256:bc9619ed7d4ffa117b5155d84b44794366bb6635178d78ed5e13a6024845c757 \
    https://files.pythonhosted.org/packages/4c/99/be75c788a492f8d77b7a1cdc1b19939ae7be0007f2028691ad371a1a33ee/duckdb-1.5.6-cp312-cp312-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl \
    /tmp/wheels/duckdb-1.5.6-cp312-cp312-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl

ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# Root runs programs by name from its PATH after the work (`tar` on the program folder), so nothing on that PATH, and
# none of its folders or their parents, may be writable by another user; the last step checks it.
RUN set -eu; \
    pip install --no-index --no-deps --no-compile /tmp/wheels/duckdb-*.whl; \
    rm -rf /tmp/wheels /root/.cache; \
    python3 -c "import duckdb; assert duckdb.__version__ == '1.5.6'"; \
    test -x /usr/bin/taskset; test -x /usr/bin/prlimit; \
    useradd --create-home --shell /bin/bash dev; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi

COPY docs/ /app/docs/
COPY sample/ /app/sample/
COPY tools/check.py /app/tools/check.py
COPY collect/collect.py /usr/local/lib/witness-collect/collect.py

# The folders writable by the working user are its home, /app/witness and the shared temporary folders (/tmp,
# /var/tmp, /dev/shm and /run/lock, which carry the sticky bit); the last step refuses any other folder that every user
# may write to.
RUN set -eu; \
    mkdir -p /app/witness; \
    chown -R root:root /app /usr/local/lib/witness-collect; \
    chmod -R a+rX,go-w /app /usr/local/lib/witness-collect; \
    chown dev:dev /app/witness; \
    chmod 0755 /app/witness; \
    mkdir -p -m 0700 /var/lib/witness-collect; \
    open=$(find / -xdev -type d -perm -0002 ! -path /tmp ! -path /var/tmp ! -path /dev/shm ! -path /run/lock -print); \
    if [ -n "$open" ]; then echo "folders writable by every user: $open" >&2; exit 1; fi

WORKDIR /app

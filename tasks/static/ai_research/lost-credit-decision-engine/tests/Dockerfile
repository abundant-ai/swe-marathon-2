# The machine that runs the delivered engine and scores it: the same Python and libraries as the
# working machine, the user `engine` the engine runs as, the checking program, and the private
# applications with their expected results, readable by root alone.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin

COPY requirements.txt /tmp/requirements.txt
RUN for try in 1 2 3 4 5; do \
      if pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
           -r /tmp/requirements.txt; then break; fi; \
      if [ "$try" = 5 ]; then exit 1; fi; sleep $((try * 15)); \
    done \
    && pip check \
    && rm /tmp/requirements.txt

# The engine's user has a fixed, uncommon uid and gid of its own, so that its process limit is
# not shared with the users of other machines on the same host.
RUN groupadd --gid 61873 engine \
    && useradd --system --uid 61873 --gid 61873 --no-create-home --home-dir /nonexistent \
         --shell /usr/sbin/nologin engine \
    && mkdir -p /app /logs/verifier /var/lib/engine-collect/out /var/lib/engine-check

COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/

# Root runs programs by name from its PATH while the check runs and after it, so no directory on
# that PATH, nothing in one and none of their parents may be writable by another user; nothing
# else on the disk may be writable by every user but the shared temporary folders.
RUN chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh /var/lib/engine-check /var/lib/engine-collect \
    && chmod 0755 /app \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /dev/shm \
           ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi

WORKDIR /

# The working machine: Python 3.12 with numpy, pandas, scipy and scikit-learn, the 2019 model
# document and the file format in /app/docs, the decision log in /app/log, the archive in
# /app/archive, the retro-score service (`rescore`, run under the vendor's own account), an
# empty /app/engine and a scratch folder, /app/work.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin

COPY requirements.txt /tmp/requirements.txt
RUN for try in 1 2 3 4 5; do \
      if pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
           -r /tmp/requirements.txt; then break; fi; \
      if [ "$try" = 5 ]; then exit 1; fi; sleep $((try * 15)); \
    done \
    && pip check \
    && rm /tmp/requirements.txt

RUN groupadd --system vendor \
    && useradd --system --gid vendor --no-create-home --home-dir /nonexistent \
         --shell /usr/sbin/nologin vendor \
    && useradd --create-home --shell /bin/bash dev \
    && mkdir -p /app/docs /app/log /app/archive /app/rescore /app/engine /app/work \
         /usr/local/lib/rescore /usr/local/lib/engine-collect /var/lib/rescore \
         /var/lib/engine-collect/out

COPY docs/ /app/docs/
COPY data/decisions-2022-2025.jsonl.xz /app/log/decisions-2022-2025.jsonl.xz
COPY data/applications-2025-2026.jsonl.xz /app/archive/applications-2025-2026.jsonl.xz
COPY data/rescore-answers.jsonl.xz /var/lib/rescore/answers.jsonl.xz
COPY rescore/RESCORE.md /app/rescore/RESCORE.md
COPY rescore/rescore /usr/local/bin/rescore
COPY rescore/rescored rescore/start /usr/local/lib/rescore/
COPY collect/ /usr/local/lib/engine-collect/

# The vendor's answers are readable by the vendor's account alone. Root runs programs by name
# from its PATH when the session ends, so no directory on that PATH, nothing in one and none of
# their parents may be writable by another user, and nothing on the disk may be writable by every
# user but the shared temporary folders; the last step checks both.
RUN chown -R root:root /app/docs /app/log /app/archive /usr/local/lib/rescore \
         /usr/local/lib/engine-collect /usr/local/bin/rescore \
    && chmod -R a+rX,go-w /app/docs /app/log /app/archive \
    && chmod 0755 /usr/local/bin/rescore /usr/local/lib/rescore /usr/local/lib/rescore/rescored \
         /usr/local/lib/rescore/start \
    && chown -R vendor:vendor /var/lib/rescore \
    && chmod 0700 /var/lib/rescore && chmod 0400 /var/lib/rescore/answers.jsonl.xz \
    && chmod 0700 /usr/local/lib/engine-collect /var/lib/engine-collect \
         /var/lib/engine-collect/out \
    && chmod 0700 /usr/local/lib/engine-collect/collect \
    && chmod 0600 /usr/local/lib/engine-collect/sessionprocs.py \
    && chown dev:dev /app/engine /app/rescore /app/work \
    && chmod 0644 /app/rescore/RESCORE.md \
    && chown root:root /app && chmod 0755 /app \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /dev/shm \
           ! -path /run/lock ! -path /app/work ! -path /app/engine ! -path /app/rescore -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi

WORKDIR /app

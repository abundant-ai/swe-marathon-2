# The separate checking machine: the same Python 3.12, cryptography 50.0.2, gcc and OpenSSL 3 libraries as the working
# machine (without the openssl command), an unprivileged user for the submitted validator, the checking program, and
# the private assets with their trust files and expected reports, readable by root only.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends gcc libc6-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /usr/bin/openssl

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --system --create-home --shell /usr/sbin/nologin c2pav \
    && mkdir -p /app /logs/verifier /var/lib/c2pa-collect /work \
    && chmod 0755 /logs && chmod 0700 /logs/verifier

COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
RUN chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && if command -v openssl; then echo "openssl command present" >&2; exit 1; fi \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

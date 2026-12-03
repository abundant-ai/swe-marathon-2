# The checking machine: the same Python 3.12 and packages as the working machine (the delivered service runs
# here), four unprivileged lane users that run it, the checking program, and the private lab programs with the
# forms a correct service produces. The packages are the same 18 PyPI files as the working machine's, kept in
# wheels/ and checked against their sha256 before they are installed, so this build needs no network.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70

COPY wheels/ /tmp/wheels/
RUN cd /tmp/wheels \
    && sha256sum -c SHA256SUMS \
    && test "$(ls *.whl | wc -l)" = 18 \
    && python3 -m pip install --no-cache-dir --no-index --no-deps /tmp/wheels/*.whl \
    && cd / && rm -rf /tmp/wheels \
    && python3 -c "import ocpp, websockets, aiohttp, jsonschema, tzdata, pypdf"

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/cases.json private/truth.json private/marker.txt /tests/private/
RUN for k in 0 1 2 3; do useradd --system --no-create-home --shell /usr/sbin/nologin "swy$k"; done \
    && mkdir -p /app /var/lib/swy /logs/verifier /work \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod 0755 /work \
    && for d in $(echo "$PATH" | tr : ' '); do [ -d "$d" ] || continue; \
         find -L "$d" -maxdepth 1 \( -type f -o -type d \) -perm /022 -exec chmod go-w {} + || true; \
         p=$(readlink -f "$d"); while [ "$p" != / ]; do chmod go-w "$p" || true; p=$(dirname "$p"); done; \
       done \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

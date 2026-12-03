# The working machine: Python 3.12 with cryptography 50.0.2, gcc with the OpenSSL 3 headers and libraries, the openssl
# command, the C2PA 2.5 specification and crJSON 2.5 pages (fetched unmodified and checked by SHA-256), the
# deployment documents, the examples, and an empty validator folder.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends gcc libc6-dev libssl-dev openssl \
    && rm -rf /var/lib/apt/lists/* \
    && dpkg-query -W -f '${Package}=${Version}\n' gcc libc6-dev libssl-dev libssl3 openssl > /usr/local/share/c2pa-packages.txt

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && python3 -c "from cryptography.hazmat.primitives.asymmetric import mldsa; mldsa.MLDSA44PrivateKey.generate()"

ADD --checksum=sha256:9a6f89cedcaffc8e3724339f56a52c08d6d4b2acf9e5bb9ae528ae114ccbc7d6 \
    https://spec.c2pa.org/specifications/specifications/2.5/specs/C2PA_Specification.html /app/spec/C2PA_Specification.html
ADD --checksum=sha256:f3e269af8fc5f9d3cf9e01ca669ff17c61e080252c2b440df32e94f0bd8ad00c \
    https://spec.c2pa.org/specifications/specifications/2.5/crJSON/crjson-format.html /app/spec/crjson-format.html
COPY spec/ATTRIBUTION.txt /app/spec/ATTRIBUTION.txt
COPY docs/ /app/docs/
COPY examples/ /app/examples/
COPY validator/ /app/validator/
COPY collect/validator-collect /usr/local/sbin/validator-collect

# Root runs programs by name from its PATH after the session (the collect step and the copying of the outputs), so no
# directory on that PATH, nothing in one and none of their parents may be writable by another user; this is checked.
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && chown -R root:root /app/spec /app/docs /app/examples /usr/local/sbin/validator-collect \
    && chmod -R a+rX,go-w /app/spec /app/docs /app/examples \
    && chmod 0700 /usr/local/sbin/validator-collect \
    && chown -R dev:dev /app/validator \
    && chmod 0755 /app \
    && mkdir -m 0700 /var/lib/c2pa-collect \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

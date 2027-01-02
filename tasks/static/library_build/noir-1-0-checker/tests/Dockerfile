# The separate checking machine. It holds the same base and toolchains as the working machine
# (the delivered checker runs here), the same Noir 1.0.0 standard library at /app/stdlib, the
# checking program, the private packages with their recorded diagnostics, six unprivileged lane
# users that run the delivered checker, and the nargo 1.0.0 release build at /opt/nargo-ref,
# which only the reference solution may run (the commit it is built from is checked below; part
# of its source, and a list of the rest, ship with the solution). The two delivered folders,
# /app/rebuild and the collect step's record in /var/lib/noircheck-collect, are copied in at the
# same paths.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126
FROM --platform=linux/amd64 ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
         python3 golang-go clang gcc g++ make libc6-dev \
    && rm -rf /var/lib/apt/lists/*
# The pinned release build is fetched while this image is built, with retries, and checked
# against its published sha256 before use.
RUN url=https://github.com/noir-lang/noir/releases/download/v1.0.0/noir-x86_64-unknown-linux-musl.tar.gz \
    && for i in 1 2 3 4 5 6; do \
         python3 -c "import shutil, sys, urllib.request; r = urllib.request.urlopen(sys.argv[1], timeout=120); shutil.copyfileobj(r, open(sys.argv[2], 'wb'))" \
           "$url" /tmp/noir-release.tar.gz && break; \
         echo "fetch attempt $i failed" >&2; rm -f /tmp/noir-release.tar.gz; sleep $((i * 10)); \
       done \
    && echo "4574920052e483b5fb66ab8b892f27ed2be715b8be884b161c4d68b9f7dcabbe  /tmp/noir-release.tar.gz" \
       | sha256sum -c -
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN groupadd --system nargoref \
    && for i in 0 1 2 3 4 5; do useradd --system --no-create-home --shell /usr/sbin/nologin "nc$i"; done \
    && mkdir -p /opt/nargo-ref /tmp/noir-release \
    && tar -xzf /tmp/noir-release.tar.gz -C /tmp/noir-release --no-same-owner \
    && install -m 0750 "$(find /tmp/noir-release -type f -name nargo | head -n 1)" /opt/nargo-ref/nargo \
    && rm -r /tmp/noir-release /tmp/noir-release.tar.gz \
    && /opt/nargo-ref/nargo --version | grep -q 'nargo version = 1.0.0' \
    && /opt/nargo-ref/nargo --version | grep -q '275d3ab1a5c916c6ea73e8d6b943f685f574500c' \
    && chown -R root:nargoref /opt/nargo-ref && chmod 0750 /opt/nargo-ref /opt/nargo-ref/nargo \
    && chmod -R go-w /usr/local/cargo \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY stdlib/ /app/stdlib/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/units.jsonl.gz /tests/private/units.jsonl.gz
RUN for t in /usr/bin/prlimit /usr/bin/ipcrm /usr/bin/python3 /bin/sh; do \
         test -x "$t" || { echo "missing $t" >&2; exit 1; }; done \
    && mkdir -p /app/rebuild /var/lib/noircheck-collect /logs/verifier /var/lib/noircheck/runs \
    && chown -R root:root /tests /app/stdlib \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /app/stdlib \
    && chmod 0711 /var/lib/noircheck /var/lib/noircheck/runs \
    && chmod 0700 /var/lib/noircheck-collect \
    && chmod 0755 /logs/verifier
WORKDIR /

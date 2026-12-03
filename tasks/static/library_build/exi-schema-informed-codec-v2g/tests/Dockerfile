# The checking machine: the same Ubuntu 24.04 base and Python 3.12 the codec was written with,
# the users exi1 to exi4 that run it (one per lane), the ISO 15118-20 schemas at
# /opt/exi/iso15118-20, and the private cases with their expected outputs under /tests, readable
# by root only.
ARG UBUNTU=ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8

FROM ${UBUNTU} AS iso
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
COPY iso15118-20.sha256 /fetch/iso15118-20.sha256
RUN set -eu; mkdir -p /fetch/iso15118-20; cd /fetch/iso15118-20; \
    base=https://standards.iso.org/iso/15118/-20/ed-1/en; \
    for f in V2G_CI_CommonMessages.xsd V2G_CI_CommonTypes.xsd V2G_CI_AC.xsd V2G_CI_DC.xsd \
             V2G_CI_ACDP.xsd V2G_CI_WPT.xsd V2G_CI_AppProtocol.xsd xmldsig-core-schema.xsd; do \
      curl --fail --silent --show-error --retry 8 --retry-all-errors --retry-delay 10 -o "$f" "$base/$f"; \
    done; \
    for f in V2G_CI_AC_DER_IEC.xsd V2G_CI_AC_DER_SAE.xsd; do \
      curl --fail --silent --show-error --retry 8 --retry-all-errors --retry-delay 10 -o "$f" "$base/Amd/1/$f"; \
    done; \
    sha256sum -c /fetch/iso15118-20.sha256

FROM ${UBUNTU}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 procps \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for u in exi1 exi2 exi3 exi4; do useradd --system --no-create-home --shell /usr/sbin/nologin "$u"; done
COPY --from=iso /fetch/iso15118-20/ /opt/exi/iso15118-20/
COPY test.sh verify.py /tests/
COPY private/cases.jsonl private/tokens.json /tests/
COPY private/cases/ /tests/cases/
RUN mkdir -p /app /logs/verifier /var/lib/exi-collect/out /var/lib/exi-runs \
    && chown -R root:root /tests /opt/exi \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/exi \
    && chmod 0711 /var/lib/exi-runs \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

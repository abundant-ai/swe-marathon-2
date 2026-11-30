# The recording runs carve-rs's x86_64 build, so this stage is x86_64 wherever it is built.
FROM --platform=linux/amd64 ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8 AS program
ENV DEBIAN_FRONTEND=noninteractive
# Packages from one dated snapshot of the Ubuntu archive, so that every x86-64 image
# built from these files gets the same versions whenever it is built: the certificates the
# snapshot's https needs come first, from the archive the base image names; then both sources move
# to it. The ports archive (arm64) has no public snapshot, so an arm64 build keeps its live pockets.
# Each fetch is retried and timed out (apt's own retries), and each update and install is tried
# up to four times a minute or more apart, so a slow or briefly failing archive delays the build
# instead of failing it; every attempt reads the same dated snapshot.
# Only Python is needed here, from the main component of the release and updates pockets.
ARG APT_SNAPSHOT=20261128T000000Z
RUN printf 'Acquire::Retries "8";\nAcquire::http::Timeout "60";\nAcquire::https::Timeout "60";\n' \
        > /etc/apt/apt.conf.d/80-retries \
    && retry() { n=1; until "$@"; do [ "$n" -ge 4 ] && return 1; sleep $((n * 60)); n=$((n + 1)); done; } \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends ca-certificates' \
    && if grep -q '^URIs: http://ports\.ubuntu\.com/' /etc/apt/sources.list.d/ubuntu.sources; then \
        [ "$(grep -c '^URIs: http://ports\.ubuntu\.com/ubuntu-ports/\?$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ]; \
    else \
        sed -i -E \
            -e "s#^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?\$#URIs: https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" \
            /etc/apt/sources.list.d/ubuntu.sources \
        && [ "$(grep -c '^URIs: https://snapshot.ubuntu.com/ubuntu/' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
        && ! grep -q '^URIs: http://' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && sed -i -E -e "s/^Components: .*/Components: main/" -e "s/^Suites: noble noble-updates noble-backports$/Suites: noble noble-updates/" \
        /etc/apt/sources.list.d/ubuntu.sources \
    && [ "$(grep -c '^Components: main$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
    && ! grep -q 'noble-backports' /etc/apt/sources.list.d/ubuntu.sources \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates' \
    && rm -rf /var/lib/apt/lists/*
COPY original/ /original/
RUN python3 -I /original/install.py /original/carve.tar.gz /original/build.txt /opt/carve/carve
COPY verifier/runcases.py verifier/recorder.py verifier/recording.py /record/
COPY private/cases.json /record/cases.json
COPY private/probes.json /record/probes.json
# Record the answers and the probes; the kept ids must hash to the sha256 original/kept_ids.txt
# names (a missing or empty file stops the build).
RUN uname -m && python3 /record/recorder.py record /opt/carve/carve /record/cases.json /record/expected.json \
        --keep /record/kept.json --report /record/timing.json \
        --probes /record/probes.json --probes-out /record/probes_expected.json \
        --expect-kept-ids "$(cat /original/kept_ids.txt)" \
    && python3 /record/recording.py /record/cases.json /record/kept.json /record/expected.json /record/timing.json /record/recording.json \
       --build /original/build.txt

FROM ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
# Packages from one dated snapshot of the Ubuntu archive, so that every x86-64 image
# built from these files gets the same versions whenever it is built: the certificates the
# snapshot's https needs come first, from the archive the base image names; then both sources move
# to it. The ports archive (arm64) has no public snapshot, so an arm64 build keeps its live pockets.
# Each fetch is retried and timed out (apt's own retries), and each update and install is tried
# up to four times a minute or more apart, so a slow or briefly failing archive delays the build
# instead of failing it; every attempt reads the same dated snapshot.
# Only Python, the C runtime and the tools below are needed here, from the main component of
# the release and updates pockets; the C runtime is named so it takes the snapshot's version.
ARG APT_SNAPSHOT=20261128T000000Z
RUN printf 'Acquire::Retries "8";\nAcquire::http::Timeout "60";\nAcquire::https::Timeout "60";\n' \
        > /etc/apt/apt.conf.d/80-retries \
    && retry() { n=1; until "$@"; do [ "$n" -ge 4 ] && return 1; sleep $((n * 60)); n=$((n + 1)); done; } \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends ca-certificates' \
    && if grep -q '^URIs: http://ports\.ubuntu\.com/' /etc/apt/sources.list.d/ubuntu.sources; then \
        [ "$(grep -c '^URIs: http://ports\.ubuntu\.com/ubuntu-ports/\?$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ]; \
    else \
        sed -i -E \
            -e "s#^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?\$#URIs: https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" \
            /etc/apt/sources.list.d/ubuntu.sources \
        && [ "$(grep -c '^URIs: https://snapshot.ubuntu.com/ubuntu/' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
        && ! grep -q '^URIs: http://' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && sed -i -E -e "s/^Components: .*/Components: main/" -e "s/^Suites: noble noble-updates noble-backports$/Suites: noble noble-updates/" \
        /etc/apt/sources.list.d/ubuntu.sources \
    && [ "$(grep -c '^Components: main$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
    && ! grep -q 'noble-backports' /etc/apt/sources.list.d/ubuntu.sources \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 libc6 libgcc-s1 libstdc++6 ca-certificates procps util-linux' \
    && rm -rf /var/lib/apt/lists/*
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY --from=program /record/kept.json /tests/private/cases.json
COPY --from=program /record/expected.json /tests/private/expected.json
COPY --from=program /record/probes.json /tests/private/probes.json
COPY --from=program /record/probes_expected.json /tests/private/probes_expected.json
COPY --from=program /record/recording.json /tests/private/recording.json
RUN mkdir -p /app /var/lib/fsmaint /logs/verifier \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh
# Nothing root may run from PATH or import into python3 is writable by anyone but root (path_gate.py).
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN python3 -I /tests/verifier/path_gate.py
WORKDIR /

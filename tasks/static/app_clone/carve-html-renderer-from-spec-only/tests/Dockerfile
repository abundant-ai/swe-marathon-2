# The recording runs carve-rs's x86_64 build, so this stage is x86_64 wherever it is built.
FROM --platform=linux/amd64 ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8 AS program
ENV DEBIAN_FRONTEND=noninteractive
# Packages from the Ubuntu 24.04 release itself (its updates and security pockets off), the same in
# every image built from this file and in the other image of this task, whenever either is built.
RUN sed -i -e 's/^Suites: noble noble-updates noble-backports$/Suites: noble/' \
        -e 's/^Suites: noble-security$/&\nEnabled: no/' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Suites: noble' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Enabled: no' /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates && rm -rf /var/lib/apt/lists/*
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
# Packages from the Ubuntu 24.04 release itself (its updates and security pockets off), the same in
# every image built from this file and in the other image of this task, whenever either is built.
RUN sed -i -e 's/^Suites: noble noble-updates noble-backports$/Suites: noble/' \
        -e 's/^Suites: noble-security$/&\nEnabled: no/' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Suites: noble' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Enabled: no' /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python-is-python3 golang-go rustc cargo gcc libc6-dev ca-certificates procps util-linux \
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

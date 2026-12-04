FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b AS launcher
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libseccomp-dev
COPY blender_offline.c /tmp/blender_offline.c
RUN cc -Wall -Wextra -Werror -O2 /tmp/blender_offline.c -lseccomp -o /usr/local/bin/blender-offline

FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends blender util-linux libseccomp2 python3-pil python3-venv ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=launcher /usr/local/bin/blender-offline /usr/local/bin/blender-offline
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/verify && /opt/verify/bin/pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
ENV PATH=/opt/verify/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN install -d /app /tests /logs/verifier
WORKDIR /tests
COPY *.py *.json crossing_prompt.md test.sh /tests/
COPY references/ /tests/references/
RUN chmod 0700 /tests/references && chmod 0600 /tests/rubric.json /tests/visual_judge.py /tests/crossing_judge.py /tests/crossing_score.py /tests/crossing_prompt.md /tests/test_accuracy.py /tests/verify.py

# The verifier's image: the same base, Python packages, raylib and CUDA toolkit as the agent's, its
# own copy of rlspeed, and the private environments. Built from tests/ after scripts/prepare.py
# staged private/.
FROM public.ecr.aws/docker/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends bash build-essential curl procps ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY private/requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt \
 && rm -rf /opt/build
RUN curl -sL https://github.com/raysan5/raylib/releases/download/5.5/raylib-5.5_linux_amd64.tar.gz | tar xz -C /opt \
 && mv /opt/raylib-5.5_linux_amd64 /opt/raylib
COPY private/rlspeed/ /opt/rlspeed/
RUN echo /opt/rlspeed > /opt/venv/lib/python3.12/site-packages/rlspeed.pth \
 && chmod -R a-w /opt/rlspeed \
 && useradd -m -u 61001 worker
# Only root reads the private environments and PufferLib's reference times.
COPY private/reference.json /tests/private/
COPY private/envs/ /tests/private/envs/
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests/test.sh \
 && mkdir -p /app /srv /logs/verifier && chmod 700 /srv /logs/verifier
ENV PATH=/opt/venv/bin:$PATH RLSPEED_RAYLIB=/opt/raylib
WORKDIR /app

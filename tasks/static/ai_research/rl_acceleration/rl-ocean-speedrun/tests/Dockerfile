# The verifier's image: the agent's (base, system and Python packages, raylib, CUDA toolkit, the
# nvcc wrapper and libdigest), its own copy of rlspeed, and the private environments. Built from
# tests/ after scripts/prepare.py staged private/. Keep the shared steps in step with
# environment/Dockerfile: the submitted trainer runs here.
FROM public.ecr.aws/docker/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash build-essential git curl ripgrep tmux procps ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY private/requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt \
 && rm -rf /opt/build
RUN curl -sL https://github.com/raysan5/raylib/releases/download/5.5/raylib-5.5_linux_amd64.tar.gz | tar xz -C /opt \
 && mv /opt/raylib-5.5_linux_amd64 /opt/raylib
ENV PATH=/opt/venv/bin:$PATH RLSPEED_RAYLIB=/opt/raylib RLSPEED_DIGEST_LIB=/opt/rlspeed/lib/libdigest.so
COPY private/rlspeed/ /opt/rlspeed/
RUN echo /opt/rlspeed > /opt/venv/lib/python3.12/site-packages/rlspeed.pth \
 && C=$(dirname $(dirname $(readlink -f $(ls /opt/venv/lib/python3.12/site-packages/nvidia/cu*/bin/nvcc | tail -1)))) \
 && printf '#!/bin/sh\nexec %s/bin/nvcc "$@"\n' "$C" > /opt/venv/bin/nvcc && chmod 755 /opt/venv/bin/nvcc \
 && mkdir -p /opt/rlspeed/lib \
 && nvcc -O3 -shared -Xcompiler -fPIC -I/opt/rlspeed/rlspeed/csrc -I$C/include /opt/rlspeed/rlspeed/csrc/digest.cu \
      -o /opt/rlspeed/lib/libdigest.so -Xlinker $(ls $C/lib*/libcudart.so* | head -1) \
 && chmod -R a-w /opt/rlspeed \
 && useradd -m -u 61001 worker
# Only root reads the private environments and PufferLib's reference times.
COPY private/reference.json /tests/private/
COPY private/envs/ /tests/private/envs/
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests/test.sh \
 && mkdir -p /app /srv /logs/verifier && chmod 700 /srv /logs/verifier
WORKDIR /app

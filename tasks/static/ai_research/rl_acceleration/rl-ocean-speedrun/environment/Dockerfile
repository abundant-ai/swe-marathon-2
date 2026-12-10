# The official python image from AWS's public mirror: Modal's builder hits Docker Hub's anonymous pull limit.
FROM public.ecr.aws/docker/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash build-essential git curl ripgrep tmux procps ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt \
 && rm -rf /opt/build
# raylib 5.5 (static), which the environment headers include.
RUN curl -sL https://github.com/raysan5/raylib/releases/download/5.5/raylib-5.5_linux_amd64.tar.gz | tar xz -C /opt \
 && mv /opt/raylib-5.5_linux_amd64 /opt/raylib
ENV PATH=/opt/venv/bin:$PATH RLSPEED_RAYLIB=/opt/raylib RLSPEED_DIGEST_LIB=/opt/rlspeed/lib/libdigest.so
# The environments, the method, the run harness, the audit and the evaluator: readable, never writable.
COPY rlspeed/ /opt/rlspeed/
RUN echo /opt/rlspeed > /opt/venv/lib/python3.12/site-packages/rlspeed.pth \
 && C=$(dirname $(dirname $(readlink -f $(ls /opt/venv/lib/python3.12/site-packages/nvidia/cu*/bin/nvcc | tail -1)))) \
 && printf '#!/bin/sh\nexec %s/bin/nvcc "$@"\n' "$C" > /opt/venv/bin/nvcc && chmod 755 /opt/venv/bin/nvcc \
 && mkdir -p /opt/rlspeed/lib \
 && nvcc -O3 -shared -Xcompiler -fPIC -I/opt/rlspeed/rlspeed/csrc -I$C/include /opt/rlspeed/rlspeed/csrc/digest.cu \
      -o /opt/rlspeed/lib/libdigest.so -Xlinker $(ls $C/lib*/libcudart.so* | head -1) \
 && useradd -m -u 10001 candidate \
 && mkdir -p /app/trainer /work \
 && chown -R candidate:candidate /app /work \
 && chmod -R a-w /opt/rlspeed
WORKDIR /app
CMD ["sleep", "infinity"]

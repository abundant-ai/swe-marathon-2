# The official python image from AWS's public mirror: Modal's builder hits Docker Hub's anonymous pull limit.
FROM public.ecr.aws/docker/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash build-essential git curl ripgrep tmux procps ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt \
 && rm -rf /opt/build
# The environments, the run harness and the evaluator: readable, never writable.
COPY rlspeed/ /opt/rlspeed/
RUN echo /opt/rlspeed > /opt/venv/lib/python3.12/site-packages/rlspeed.pth \
 && useradd -m -u 10001 candidate \
 && mkdir -p /app/trainer /work \
 && chown -R candidate:candidate /app /work \
 && chmod -R a-w /opt/rlspeed
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
CMD ["sleep", "infinity"]

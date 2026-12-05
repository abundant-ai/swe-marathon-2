FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates git tmux procps asciinema \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN useradd --uid 10001 --create-home --shell /bin/bash dev

WORKDIR /app
COPY app/ /app/

RUN chown -R dev:dev /app \
 && if [ -d /app/data ]; then chown -R root:root /app/data && chmod -R a-w /app/data; fi

ENV PYTHONPATH="/app:${PYTHONPATH:-}"
ENV OMP_NUM_THREADS=4

USER dev

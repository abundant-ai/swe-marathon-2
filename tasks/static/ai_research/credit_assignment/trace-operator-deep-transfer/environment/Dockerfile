FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PYTHONPATH=/app XLA_PYTHON_CLIENT_PREALLOCATE=false
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-pip python-is-python3 ca-certificates git ripgrep less procps \
    && rm -rf /var/lib/apt/lists/*
# JAX with its CUDA 12 wheels; the NVIDIA driver comes from the host at run time.
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --all-groups --extra cuda --no-hashes --no-emit-project \
        -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
RUN useradd --uid 10001 --create-home dev
COPY credit_lab/ /app/credit_lab/
RUN mkdir -p /app/trace_op /app/report/figures /app/experiments /app/dev \
    && chown -R root:root /app/credit_lab && chmod -R a+rX,go-w /app/credit_lab \
    && chown -R dev:dev /app/trace_op /app/report /app/experiments /app/dev \
    && chown dev:dev /app
WORKDIR /app
USER dev

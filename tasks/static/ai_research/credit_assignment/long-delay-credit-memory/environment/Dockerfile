# Agent image. scripts/package.py stages common/delay_lab next to this file as delay_lab/.
FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PYTHONPATH=/app
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-pip python-is-python3 ca-certificates curl git ripgrep less procps util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
RUN useradd --uid 10001 --create-home dev
COPY delay_lab/ /app/delay_lab/
RUN mkdir -p /app/delay_agent /app/report/figures /app/experiments /app/dev \
    && chown -R root:root /app/delay_lab && chmod -R a+rX,go-w /app/delay_lab \
    && chown -R dev:dev /app/delay_agent /app/report /app/experiments /app/dev \
    && chown dev:dev /app
WORKDIR /app
USER dev

# PyTorch's CUDA wheels carry their own CUDA libraries; the base supplies the driver interface.
FROM nvidia/cuda:12.8.1-base-ubuntu24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
RUN find /etc/apt -type f \( -name '*.sources' -o -name '*.list' \) \
    -exec sed -i -e 's|http://archive.ubuntu.com/|https://archive.ubuntu.com/|g' \
                 -e 's|http://security.ubuntu.com/|https://security.ubuntu.com/|g' {} + \
    && apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv git ripgrep ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
# Supplied Python packages live outside the writable workspace. The dev group
# adds plotting and test tools for the researcher's own experiments.
COPY pyproject.toml uv.lock /opt/project/
RUN UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never \
    uv sync --project /opt/project --frozen --group dev --no-cache
# The runtime package, staged from the task's common/ folder by scripts/prepare.py.
COPY data/plasticity_retention_runtime/ /opt/venv/lib/python3.12/site-packages/plasticity_retention_runtime/
# Example streams, their datasets, the plain Adam learner, and reference results.
COPY resources/ /opt/plasticity_retention/
COPY data/datasets/ /opt/plasticity_retention/datasets/
COPY data/references.json /opt/plasticity_retention/references.json
# No starter learner: an untouched workspace has no package to import.
RUN useradd --uid 10001 --create-home researcher \
    && mkdir -p /app/plasticity_retention_learner /app/experiments \
    && chown -R researcher:researcher /app && chmod -R a+rX /opt/plasticity_retention
ENV PATH="/opt/venv/bin:${PATH}" PYTHONPATH=/app
WORKDIR /app
CMD ["sleep", "infinity"]

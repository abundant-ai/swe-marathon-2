FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends bash git curl ripgrep ca-certificates && rm -rf /var/lib/apt/lists/*
# Pinned Python packages, CUDA build of JAX included: the wheels carry the CUDA
# libraries, so the image needs only the host's NVIDIA driver at run time.
COPY pyproject.toml uv.lock /opt/project/
RUN cd /opt/project && UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-cache && rm -rf /opt/project
# The framework is the candidate's starting material, staged from common/usrl by
# scripts/prepare.py. It is installed in editable mode because it reads its
# presets from configs/ beside the package. Root owns it and the candidate
# cannot write to it; the verifier has its own copy.
COPY usrl/ /opt/usrl/
RUN uv pip install --python /opt/venv/bin/python --no-deps --no-build-isolation --no-cache --offline -e /opt/usrl \
    && /opt/venv/bin/python -m compileall -q /opt/usrl/usrl \
    && chown -R root:root /opt/usrl && chmod -R a+rX,a-w /opt/usrl
RUN useradd -m -u 10001 candidate && mkdir -p /app/method /app/experiments && chown -R candidate:candidate /app
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
CMD ["sleep", "infinity"]

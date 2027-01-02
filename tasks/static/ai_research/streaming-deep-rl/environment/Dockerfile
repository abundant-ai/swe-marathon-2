FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends bash git curl ripgrep ca-certificates libgl1 libegl1 libosmesa6 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/project/
# The GPU build of JAX is for the candidate's experiments. The delivered
# learner is compiled and run on CPU by the runner.
RUN cd /opt/project && UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --extra gpu --no-cache
# The runner is the candidate's only starting material; there is no example learner.
COPY app/runner/ /app/runner/
RUN mkdir -p /app/streamer /app/experiments && useradd -m -u 10001 candidate && chown -R candidate:candidate /app
ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/app MUJOCO_GL=egl
WORKDIR /app
CMD ["sleep", "infinity"]

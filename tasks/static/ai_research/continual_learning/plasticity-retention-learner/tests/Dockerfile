# Same base and packages as the development image, so learners behave the same.
FROM nvcr.io/nvidia/cuda:12.8.1-base-ubuntu24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
RUN find /etc/apt -type f \( -name '*.sources' -o -name '*.list' \) \
    -exec sed -i -e 's|http://archive.ubuntu.com/|https://archive.ubuntu.com/|g' \
                 -e 's|http://security.ubuntu.com/|https://security.ubuntu.com/|g' {} + \
    && apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY private/pyproject.toml private/uv.lock /opt/project/
RUN UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never \
    uv sync --project /opt/project --frozen --group dev --no-cache
# The source review's client, pinned by version. The learner's own environment does not have it.
RUN uv pip install --python /opt/venv/bin/python --no-cache \
    "pydantic-ai-slim[openai]==2.68.0" "openai==3.49.0"
COPY private/plasticity_retention_runtime/ /opt/venv/lib/python3.12/site-packages/plasticity_retention_runtime/
# The learner runs as one of these users and the process that predicts from
# its saved files as the other. Each can read the worker script and the copy
# of the submitted package, and write only in the folder it is given; neither
# has a home folder.
RUN useradd --uid 10002 --no-create-home --home-dir /nonexistent learner \
    && useradd --uid 10003 --no-create-home --home-dir /nonexistent reader \
    && mkdir -p /opt/worker /opt/submission /var/lib/learner /app /logs/verifier \
    && chmod 711 /var/lib/learner && chmod 700 /logs/verifier
COPY verifier/worker_main.py /opt/worker/worker_main.py
RUN chmod 755 /opt/worker && chmod 644 /opt/worker/worker_main.py
# Private streams, references, datasets, and the evaluation code are readable by root only.
COPY private/panel.json /tests/private/panel.json
COPY private/datasets/ /tests/private/datasets/
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests /tests/test.sh
WORKDIR /app

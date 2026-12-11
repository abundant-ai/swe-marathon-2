FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libegl1 libosmesa6 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/project/
RUN cd /opt/project && UV_PROJECT_ENVIRONMENT=/opt/verifier UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-cache && rm -rf /opt/project
# The runner the evaluation uses is the verifier's own copy, never one restored
# from the candidate's /app.
COPY trusted/runner/ /opt/trusted/runner/
# sandbox builds the submitted learner into programs; evalrun executes those
# programs. Neither can read the evaluation settings or the reward directory.
RUN useradd -r -M -s /usr/sbin/nologin sandbox && useradd -r -M -s /usr/sbin/nologin evalrun \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
COPY private/eval.json /tests/private/eval.json
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests/test.sh && mkdir -p /app /logs/verifier && chmod 700 /logs/verifier
WORKDIR /app

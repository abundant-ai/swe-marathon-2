FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
# Pinned Python packages, CUDA build of JAX included: the wheels carry the CUDA
# libraries, so the image needs only the host's NVIDIA driver at run time.
COPY pyproject.toml uv.lock /opt/project/
RUN cd /opt/project && UV_PROJECT_ENVIRONMENT=/opt/verifier UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-cache && rm -rf /opt/project
# The framework the evaluation uses is the verifier's own copy, staged from
# common/usrl by scripts/prepare.py, never one restored from the candidate's
# container. It is installed in editable mode because it reads its presets from
# configs/ beside the package. Root owns it and nobody else can write to it.
COPY usrl/ /opt/usrl/
RUN uv pip install --python /opt/verifier/bin/python --no-deps --no-build-isolation --no-cache --offline -e /opt/usrl \
    && /opt/verifier/bin/python -m compileall -q /opt/usrl/usrl \
    && chown -R root:root /opt/usrl && chmod -R a+rX,go-w /opt/usrl
# sandbox builds the submitted method into programs; evalrun loads and runs those
# programs. Neither can read the evaluation settings or the reward directory.
RUN useradd -r -M -s /usr/sbin/nologin sandbox && useradd -r -M -s /usr/sbin/nologin evalrun \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
COPY private/eval.json /tests/private/eval.json
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests/test.sh && mkdir -p /app /logs/verifier && chmod 700 /logs/verifier
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

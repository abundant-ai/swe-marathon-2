FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM python:3.13-slim
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends bash git curl ripgrep ca-certificates && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/project/
ENV TIKTOKEN_CACHE_DIR=/opt/tokenizers
# The uv settings apply to this build step only, so the agent's own uv use is
# unaffected. The project files list packages this image never installs, so
# they are removed once the environment is built.
RUN cd /opt/project && UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-cache && /opt/venv/bin/python -c 'import tiktoken; tiktoken.get_encoding("o200k_base")' && cd / && rm -rf /opt/project
# Development gets plain example histories and the SDK. The assistant, the
# applications and the session runner exist only in the verifier image.
COPY data/examples.json /opt/examples/histories.json
COPY data/strawberry_sdk/ /opt/venv/lib/python3.13/site-packages/strawberry_sdk/
COPY public_gateway.py /opt/
COPY start.sh /usr/local/bin/
# No starter code: a workspace left untouched has no memory.py and scores 0.
RUN mkdir -p /app/strawberry && useradd -m -u 10001 candidate && chown -R candidate:candidate /app && chmod 755 /usr/local/bin/start.sh
ENV PATH=/opt/venv/bin:$PATH STRAWBERRY_PUBLIC_GATEWAY=http://127.0.0.1:8088/v1
WORKDIR /app
ENTRYPOINT ["/usr/local/bin/start.sh"]
CMD ["sleep","infinity"]

# A distinct evaluation image, sharing the CUDA base and locked GPU runtime.
FROM nvidia/cuda:12.9.1-devel-ubuntu24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-dev python3-venv bash git ripgrep ca-certificates curl nodejs npm procps jq tar gzip unzip build-essential libnuma1 iptables util-linux \
    && rm -rf /var/lib/apt/lists/*
# Packaging copies the canonical environment inputs into this build context.
# Harbor builds tests/ independently, so COPY cannot reach ../../environment/.
COPY gpu-runtime/pyproject.toml gpu-runtime/uv.lock /opt/runtime-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/runtime uv sync --project /opt/runtime-project --frozen --no-dev --no-cache
# Match the agent image's application SDK without changing the GPU service.
COPY gpu-runtime/application/pyproject.toml gpu-runtime/application/uv.lock /opt/application-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/application uv sync --project /opt/application-project --frozen --no-dev --no-cache
# Match the development image's offline tokenizer cache in fresh evaluation.
ENV TIKTOKEN_CACHE_DIR="/opt/tokenizers/tiktoken"
RUN /opt/application/bin/python -c 'import tiktoken; tiktoken.get_encoding("cl100k_base")' && chmod -R a+rX /opt/tokenizers
COPY gpu-runtime/resources/ /opt/resources/
RUN /opt/runtime/bin/python -c 'from importlib.metadata import version; from pathlib import Path; assert "# Chroma " + version("chromadb") + " Python API reference" in Path("/opt/resources/chroma-api.md").read_text()'
RUN /opt/runtime/bin/python /opt/resources/prepare_model.py
COPY gpu-runtime/data/corpus.json /data/
RUN useradd --uid 10001 --create-home candidate && mkdir -p /app \
    && chmod -R a+rX /opt/resources /opt/models /data && chown candidate:candidate /app
# Give every broker worker identity an account. Libraries such as PyTorch look up
# the current user, which fails for a numeric ID with no /etc/passwd entry:
# 10002 indexing, 10003 embedding server, 10004 preflight, 20000+ generation and
# 30000+ CLI workers (one per concurrent question; 100 covers the configured 50).
RUN for uid in 10002 10003 10004 $(seq 20000 20099) $(seq 30000 30099); do \
        groupadd --gid "$uid" "orange-$uid" \
        && useradd --uid "$uid" --gid "$uid" --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin "orange-$uid" || exit 1; \
    done
ENV PATH="/app:/opt/application/bin:/opt/runtime/bin:${PATH}"
ENV PYTHONPATH="/opt/resources"
ENV HF_HUB_OFFLINE="1" TRANSFORMERS_OFFLINE="1" HF_HUB_DISABLE_TELEMETRY="1"
WORKDIR /app
COPY gpu-runtime/broker/ /opt/broker/
RUN chown -R root:root /opt/broker && chmod -R go-rwx /opt/broker \
    && chmod 700 /opt/broker/runtime-entrypoint.sh
ENTRYPOINT ["/opt/broker/runtime-entrypoint.sh"]
# Only the verifier image installs the judge SDK and private grading material.
# The verifier starts its own broker after restoring and protecting /app.
ENTRYPOINT []
# The verifier runs as root, so the submission directory must not be on its
# PATH. This replaces the development PATH above. The application client adds
# /app only for the unprivileged processes it starts.
ENV PATH="/opt/application/bin:/opt/runtime/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
WORKDIR /tests
COPY pyproject.toml uv.lock /opt/verifier-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/verifier uv sync --project /opt/verifier-project --frozen --no-dev --no-cache
# Dedicated Harbor verifier images must contain /tests/test.sh at build time.
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
RUN chmod 700 /tests && chmod 700 /tests/test.sh

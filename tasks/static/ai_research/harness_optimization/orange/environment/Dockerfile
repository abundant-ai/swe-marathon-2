# SGLang compiles CUDA kernels locally; Ubuntu 24.04 supplies Python 3.12.
FROM nvidia/cuda:12.9.1-devel-ubuntu24.04
# Install a fixed uv version for dependency management.
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
# Shell, search, build, and Node tools support application development and agent setup.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-dev python3-venv bash git ripgrep ca-certificates curl nodejs npm procps jq tar gzip unzip build-essential libnuma1 iptables util-linux \
    && rm -rf /var/lib/apt/lists/*
# Keep the supplied Python packages outside the application's writable workspace.
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/runtime uv sync --project /opt/runtime-project --frozen --no-dev --no-cache
# PydanticAI's SDK is newer than SGLang's pinned SDK; isolate application packages.
COPY application/pyproject.toml application/uv.lock /opt/application-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/application uv sync --project /opt/application-project --frozen --no-dev --no-cache
# Populate tokenizer data at build time; runtime network access cannot fetch it.
ENV TIKTOKEN_CACHE_DIR="/opt/tokenizers/tiktoken"
RUN /opt/application/bin/python -c 'import tiktoken; tiktoken.get_encoding("cl100k_base")' && chmod -R a+rX /opt/tokenizers
# Resource documentation and the local embedding helper are discoverable here.
COPY resources/ /opt/resources/
# Keep the offline database reference aligned with the installed package.
RUN /opt/runtime/bin/python -c 'from importlib.metadata import version; from pathlib import Path; assert "# Chroma " + version("chromadb") + " Python API reference" in Path("/opt/resources/chroma-api.md").read_text()'
# Download the merged Jina text-retrieval tower for native SGLang serving.
# Source: jinaai/jina-embeddings-v5-text-small-retrieval, revision
# 6856e76bb72982e58de0620458a4e8b3614da340 (declared in resources/jina.py).
# The runner attaches the GPU; PyTorch and the model files are installed in this image.
RUN /opt/runtime/bin/python /opt/resources/prepare_model.py
# Keep only the corpus in /data; attribution and provenance are in /opt/resources/corpus.
COPY data/corpus.json /data/
# Start with an empty application directory owned by the unprivileged task user.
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
# Make application commands, the supplied Python runtime, and helpers easy to find.
ENV PATH="/app:/opt/application/bin:/opt/runtime/bin:${PATH}"
ENV PYTHONPATH="/opt/resources"
# Load the bundled Hugging Face model from disk without Hub requests or telemetry.
ENV HF_HUB_OFFLINE="1" TRANSFORMERS_OFFLINE="1" HF_HUB_DISABLE_TELEMETRY="1"
WORKDIR /app

# The runtime service runs as root and starts before any application process.
# Its code is readable by root only: nothing another user can read under
# /opt/resources describes how the service records or classifies requests.
COPY broker/ /opt/broker/
RUN chown -R root:root /opt/broker && chmod -R go-rwx /opt/broker \
    && chmod 700 /opt/broker/runtime-entrypoint.sh
ENTRYPOINT ["/opt/broker/runtime-entrypoint.sh"]

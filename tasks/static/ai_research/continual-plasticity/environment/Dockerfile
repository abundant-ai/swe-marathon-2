# Development image for the class-incremental CIFAR-100 harness.
# The build context is this directory; .dockerignore lists the only inputs.
# PyTorch's wheel carries its own CUDA 12.8 libraries; the CUDA base image adds
# the compiler toolchain that torch.compile and Triton need. Ubuntu 24.04
# supplies Python 3.12.
FROM nvidia/cuda:12.9.1-devel-ubuntu24.04
# Install a fixed uv version for dependency management.
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
# Shell, search, build and Node tools for development work and agent setup.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-dev python3-venv build-essential bash git ripgrep ca-certificates curl \
    nodejs npm procps tmux less jq tar gzip xz-utils unzip \
    && rm -rf /var/lib/apt/lists/*
# The supplied Python packages live outside the writable workspace.
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN UV_PROJECT_ENVIRONMENT=/opt/runtime uv sync --project /opt/runtime-project --frozen --no-dev --no-cache
# Harness source, its guide and the reference runs.
COPY resources/ /opt/resources/
# CIFAR-100: the training set, 50 test images per class, and the class names.
COPY data/cifar-100-python/train data/cifar-100-python/test data/cifar-100-python/meta /opt/data/cifar-100-python/
# The harness stays importable when PYTHONPATH is replaced, through a .pth file.
# Everything under /opt/resources and /opt/data belongs to root and is read-only
# for the unprivileged account; /app starts with three empty directories.
# The account's home, /home/agent, is its writable space outside /app.
RUN echo /opt/resources > "$(/opt/runtime/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/incremental_cifar.pth" \
    && useradd --uid 10001 --create-home --shell /bin/bash agent \
    && mkdir -p /app/learner /app/results /app/dev \
    && chown -R agent:agent /app \
    && chown -R root:root /opt/resources /opt/data /opt/runtime /opt/runtime-project \
    && chmod -R a+rX,go-w /opt/resources /opt/data /opt/runtime /opt/runtime-project \
    && test -d /opt/resources/incremental_cifar && test -f /opt/resources/README.md \
    && test -d /opt/resources/reference_runs \
    && test -z "$(find /opt/resources /opt/data -name __pycache__ -o -name '*.pyc')" \
    && test -z "$(find /app/learner /app/results /app/dev -mindepth 1)"
ENV PATH="/opt/runtime/bin:${PATH}"
ENV PYTHONPATH="/opt/resources"
# Keep bytecode out of the read-only tree and out of the delivered package.
ENV PYTHONDONTWRITEBYTECODE="1"
# Build-time self-check as the unprivileged account: the harness imports, the
# data loads with 50 test images per class, and the supplied trees reject writes.
USER agent
RUN python -c 'import numpy, torch, incremental_cifar; from pathlib import Path; from incremental_cifar import data; a = data.load_cifar100(Path("/opt/data/cifar-100-python")); assert a.train_labels.shape == (50000,), a.train_labels.shape; assert numpy.bincount(a.test_labels, minlength=100).tolist() == [50] * 100' \
    && ! touch /opt/resources/probe 2>/dev/null \
    && ! touch /opt/data/cifar-100-python/probe 2>/dev/null \
    && test "$(id -u)" = 10001 \
    && test -w /home/agent && test -w /app/learner \
    && command -v tar xz >/dev/null
USER root
WORKDIR /app

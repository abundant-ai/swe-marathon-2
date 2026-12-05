FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PYTHONPATH=/app
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-pip python-is-python3 ca-certificates curl git ripgrep less procps \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
RUN useradd --uid 10001 --create-home dev
ARG ELAN_VERSION=v4.1.2
ENV ELAN_HOME=/opt/elan PATH=/opt/elan/bin:$PATH
RUN curl -sSfL "https://github.com/leanprover/elan/releases/download/${ELAN_VERSION}/elan-x86_64-unknown-linux-gnu.tar.gz" \
        | tar -xz -C /tmp \
    && /tmp/elan-init -y --no-modify-path --default-toolchain none && rm /tmp/elan-init \
    && git config --system --add safe.directory '*'
COPY formal/ /opt/formal/
RUN cd /opt/formal && elan toolchain install "$(cat lean-toolchain)" && elan default "$(cat lean-toolchain)" \
    && lake update && lake exe cache get && lake build Spec \
    && chown -R root:root /opt/elan /opt/formal && chmod -R a+rX,go-w /opt/elan /opt/formal
COPY credit_lab/ /app/credit_lab/
RUN mkdir -p /app/td_learner /app/report/figures /app/experiments /app/dev /app/formal/.lake /app/formal/Claims \
    && cp /opt/formal/lakefile.toml /opt/formal/lean-toolchain /opt/formal/lake-manifest.json /opt/formal/Spec.lean \
        /opt/formal/Claims.lean /opt/formal/README.md /app/formal/ \
    && ln -s /opt/formal/.lake/packages /app/formal/.lake/packages \
    && chown -R root:root /app/credit_lab && chmod -R a+rX,go-w /app/credit_lab \
    && chown -R dev:dev /app/td_learner /app/report /app/experiments /app/dev /app/formal \
    && chown dev:dev /app
WORKDIR /app
USER dev

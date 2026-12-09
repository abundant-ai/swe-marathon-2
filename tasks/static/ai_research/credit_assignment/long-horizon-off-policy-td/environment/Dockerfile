FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    PYTHONPATH=/app
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        python3 python3-pip python-is-python3 ca-certificates curl git ripgrep less procps \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
RUN useradd --uid 10001 --create-home dev
ARG ELAN_VERSION=v4.1.2
ENV ELAN_HOME=/opt/elan PATH=/opt/elan/bin:$PATH
# Build hosts sometimes fail to resolve github.com for a while, so every network step retries.
RUN curl -sSfL --retry 6 --retry-delay 15 --retry-all-errors -o /tmp/elan.tar.gz \
        "https://github.com/leanprover/elan/releases/download/${ELAN_VERSION}/elan-x86_64-unknown-linux-gnu.tar.gz" \
    && tar -xzf /tmp/elan.tar.gz -C /tmp && rm /tmp/elan.tar.gz \
    && /tmp/elan-init -y --no-modify-path --default-toolchain none && rm /tmp/elan-init \
    && git config --system --add safe.directory '*'
COPY formal/ /opt/formal/
RUN cd /opt/formal && T="$(cat lean-toolchain)" && for i in 1 2 3 4 5 6; do \
        { elan toolchain install "$T" || elan toolchain list | grep -qF "$T"; } \
        && elan default "$T" && lake update && lake exe cache get && break; \
        [ "$i" = 6 ] && exit 1; rm -rf .lake/packages; sleep $((20 * i)); done \
    && lake build Spec \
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

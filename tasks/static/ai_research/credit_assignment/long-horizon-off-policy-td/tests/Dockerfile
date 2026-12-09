FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates curl git procps util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY runtime/pyproject.toml runtime/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
# The learner and its unit tests run with exactly the solver image's Python packages.
COPY learner-env/pyproject.toml learner-env/uv.lock /opt/learner-project/
RUN cd /opt/learner-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv venv --python /usr/bin/python3 /opt/learner-env \
    && uv pip install --python /opt/learner-env/bin/python --no-cache -r requirements.txt \
    && chmod -R a+rX,go-w /opt/learner-env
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
RUN rm -f /opt/formal/Claims.lean /opt/formal/README.md
COPY credit_lab/ /opt/verifier-lib/credit_lab/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
# tdsand0-3: one user per parallel learner process (grade_config "workers": 4), so concurrent runs
# cannot signal or read each other's processes.
RUN useradd --system --no-create-home --shell /usr/sbin/nologin leanbuild \
    && for i in 0 1 2 3; do useradd --system --no-create-home --shell /usr/sbin/nologin "tdsand$i"; done \
    && mkdir -p /app /logs/verifier /var/lib/td-scratch \
    && chown -R root:root /tests /opt/verifier-lib /var/lib/td-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib && chmod 0711 /var/lib/td-scratch
WORKDIR /

FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8 \
    XLA_PYTHON_CLIENT_PREALLOCATE=false
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates procps util-linux \
    && rm -rf /var/lib/apt/lists/*
# The verifier: the JAX stack (with CUDA 12 wheels) plus the judge clients.
COPY runtime/pyproject.toml runtime/uv.lock /opt/verifier-project/
RUN cd /opt/verifier-project && uv export --frozen --no-dev --extra cuda --no-hashes --no-emit-project \
        -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
# Submitted code (the tracing worker and the unit tests) runs with exactly the solver image's packages.
COPY agent-env/pyproject.toml agent-env/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --all-groups --extra cuda --no-hashes --no-emit-project \
        -o requirements.txt \
    && uv venv --python /usr/bin/python3 /opt/runtime-env \
    && uv pip install --python /opt/runtime-env/bin/python --no-cache -r requirements.txt \
    && chmod -R a+rX,go-w /opt/runtime-env
COPY credit_lab/ /opt/verifier-lib/credit_lab/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
# opsand0: tracing worker; opsand1: unit tests. Neither can read /tests.
RUN for i in 0 1; do useradd --system --no-create-home --shell /usr/sbin/nologin "opsand$i"; done \
    && mkdir -p /app /logs/verifier /var/lib/op-scratch \
    && chown -R root:root /tests /opt/verifier-lib /var/lib/op-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib && chmod 0711 /var/lib/op-scratch
WORKDIR /

FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*
COPY runtime/pyproject.toml runtime/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
COPY credit_lab/ /opt/verifier-lib/credit_lab/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
RUN mkdir -p /app /logs/verifier /var/lib/td-scratch \
    && chown -R root:root /tests /opt/verifier-lib /var/lib/td-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib && chmod 0711 /var/lib/td-scratch
WORKDIR /

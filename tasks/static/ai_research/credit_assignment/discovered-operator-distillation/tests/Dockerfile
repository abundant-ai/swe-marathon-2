# Verifier image: CPU only. The rule processes run in /opt/rule-env, built from the solver image's lock
# (without the CUDA wheels' GPU use: JAX is forced onto the CPU by the worker).
FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates procps util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY runtime/pyproject.toml runtime/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
COPY rule-env/pyproject.toml rule-env/uv.lock /opt/rule-project/
RUN cd /opt/rule-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv venv --python /usr/bin/python3 /opt/rule-env \
    && uv pip install --python /opt/rule-env/bin/python --no-cache -r requirements.txt \
    && chmod -R a+rX,go-w /opt/rule-env
COPY rulelab/ /opt/verifier-lib/rulelab/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
# dodsand0-3: one user per parallel rule process (grade_config "workers": 4).
RUN for i in 0 1 2 3; do useradd --system --no-create-home --shell /usr/sbin/nologin "dodsand$i"; done \
    && mkdir -p /app /logs/verifier /var/lib/dod-scratch \
    && chown -R root:root /tests /opt/verifier-lib /var/lib/dod-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib && chmod 0711 /var/lib/dod-scratch
WORKDIR /

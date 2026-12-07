# Verifier image. scripts/package.py stages runtime/ (verifier-env), agent-env/ (environment project),
# delay_lab/ (from common/), and private/ next to this file.
FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates procps util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY runtime/pyproject.toml runtime/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
# The agent and its unit tests run with exactly the agent image's Python packages.
COPY agent-env/pyproject.toml agent-env/uv.lock /opt/agent-project/
RUN cd /opt/agent-project && uv export --frozen --all-groups --no-hashes --no-emit-project -o requirements.txt \
    && uv venv --python /usr/bin/python3 /opt/agent-env \
    && uv pip install --python /opt/agent-env/bin/python --no-cache -r requirements.txt \
    && chmod -R a+rX,go-w /opt/agent-env
# The full public library (the verifier's own imports and the agent's unit tests) and the reduced
# library on the path of measured training runs: only delay_lab.types and the reference agents.
COPY delay_lab/ /opt/delay-lab-public/delay_lab/
COPY delay_lab/__init__.py delay_lab/types.py /opt/verifier-lib/delay_lab/
COPY delay_lab/references/ /opt/verifier-lib/delay_lab/references/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
# dlsand0-3: one user per parallel training run (grade_config "workers": 4), so concurrent runs
# cannot signal or read each other's processes.
RUN for i in 0 1 2 3; do useradd --system --no-create-home --shell /usr/sbin/nologin "dlsand$i"; done \
    && mkdir -p /app /logs/verifier /var/lib/delay-scratch \
    && chown -R root:root /tests /opt/verifier-lib /opt/delay-lab-public /var/lib/delay-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib /opt/delay-lab-public && chmod 0711 /var/lib/delay-scratch
WORKDIR /

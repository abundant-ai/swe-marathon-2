FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python-is-python3 ca-certificates procps util-linux \
    && rm -rf /var/lib/apt/lists/*
# The verifier's own packages: coop_lab's numerics and the judge clients.
COPY runtime/pyproject.toml runtime/uv.lock /opt/runtime-project/
RUN cd /opt/runtime-project && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r requirements.txt
# The learner and its unit tests run with the agent image's packages, without the optional GPU group.
COPY learner-env/pyproject.toml learner-env/uv.lock /opt/learner-project/
RUN cd /opt/learner-project && uv export --frozen --group dev --no-hashes --no-emit-project -o requirements.txt \
    && uv venv --python /usr/bin/python3 /opt/learner-env \
    && uv pip install --python /opt/learner-env/bin/python --no-cache -r requirements.txt \
    && chmod -R a+rX,go-w /opt/learner-env
COPY coop_lab/ /opt/verifier-lib/coop_lab/
COPY verifier/worker.py /opt/verifier-lib/worker.py
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/ /tests/private/
# mcsand0-5: one user per parallel learner process (grade_config "workers": 6).
RUN for i in 0 1 2 3 4 5; do useradd --system --no-create-home --shell /usr/sbin/nologin "mcsand$i"; done \
    && mkdir -p /app /logs/verifier /var/lib/mc-scratch \
    && chown -R root:root /tests /opt/verifier-lib /var/lib/mc-scratch \
    && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/verifier-lib && chmod 0711 /var/lib/mc-scratch
WORKDIR /

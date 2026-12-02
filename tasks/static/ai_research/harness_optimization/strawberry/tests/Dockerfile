FROM ghcr.io/astral-sh/uv:0.13.7 AS uv
FROM python:3.13-slim AS pythonbase
COPY --from=uv /uv /usr/local/bin/uv
ENV TIKTOKEN_CACHE_DIR=/opt/tokenizers UV_PYTHON_DOWNLOADS=never
WORKDIR /opt/project
COPY private/pyproject.toml private/uv.lock ./
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --frozen --no-dev --no-cache && /opt/venv/bin/python -c 'import tiktoken; tiktoken.get_encoding("o200k_base")'
FROM pythonbase AS worker
COPY private/runtime/strawberry_sdk/ /opt/venv/lib/python3.13/site-packages/strawberry_sdk/
COPY private/runtime/worker_main.py /opt/worker_main.py
COPY private/runtime/process_rules.py /opt/venv/lib/python3.13/site-packages/process_rules.py
# The interpreter sees only this filesystem and its own writable state after chroot.
# The same command-line tools as the development image, for stores that call them.
RUN apt-get update && apt-get install -y --no-install-recommends git ripgrep && rm -rf /var/lib/apt/lists/*
RUN ln -sf /opt/venv/bin/python /usr/local/bin/worker-python && mkdir -p /app /state && find / -xdev -type f -perm /6000 -exec chmod a-s {} + && chmod 755 /tmp /var/tmp
FROM pythonbase AS compiler
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libseccomp-dev
COPY verifier/launch_worker.c /tmp/launcher.c
RUN cc -O2 -Wall -Werror /tmp/launcher.c -lseccomp -o /usr/local/bin/launch-strawberry-worker
FROM pythonbase
RUN apt-get update && apt-get install -y --no-install-recommends libseccomp2 && rm -rf /var/lib/apt/lists/* && uv sync --frozen --group verifier --no-cache
COPY --from=compiler /usr/local/bin/launch-strawberry-worker /usr/local/bin/
COPY --from=worker / /opt/worker-root/
COPY private/runtime/sessions/ /opt/venv/lib/python3.13/site-packages/sessions/
COPY private/runtime/strawberry_sdk/ /opt/venv/lib/python3.13/site-packages/strawberry_sdk/
COPY private/runtime/process_rules.py /opt/venv/lib/python3.13/site-packages/process_rules.py
COPY private/lib/ /opt/venv/lib/python3.13/site-packages/
COPY private/notices/ /usr/share/doc/strawberry/
# Only the verifier receives hidden scripts, grading code, state and model credentials.
COPY private/panel.json private/background.json /tests/private/
COPY private/personas/ /tests/private/personas/
COPY private/trajectories/ /tests/private/trajectories/
# Each visit's check file travels in one archive and is put back in its folder here.
COPY private/visit_checks.tar /tmp/visit_checks.tar
RUN tar -xf /tmp/visit_checks.tar -C /tests/private/trajectories && rm /tmp/visit_checks.tar
COPY verifier/ /tests/verifier/
COPY test.sh verify.py /tests/
RUN chmod 700 /tests /tests/test.sh && mkdir -p /app /logs/verifier && chmod 700 /logs/verifier
WORKDIR /app

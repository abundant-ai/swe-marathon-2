FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends bash procps ca-certificates && rm -rf /var/lib/apt/lists/*
COPY private/requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt && rm -rf /opt/build
# Craftax builds its texture cache on first use and writes it beside its code;
# build it now, while the package folder is still writable.
RUN /opt/venv/bin/python -c "from craftax.craftax.constants import load_all_textures; load_all_textures()"
COPY private/craftax_teacher/ /opt/craftax_teacher/craftax_teacher/
RUN echo /opt/craftax_teacher > /opt/venv/lib/python3.12/site-packages/craftax_teacher.pth \
 && useradd -u 61001 -M worker \
 && chmod -R a-w /opt/craftax_teacher
# Only this image holds the private seeds, the reference scores and the checks.
COPY private/seeds.json private/reference.json /tests/private/
COPY verifier/ /tests/verifier/
# The worker user runs the trace script here, so it alone is readable outside root.
COPY worker/ /opt/worker/
COPY test.sh verify.py /tests/
RUN chmod -R go-rwx /tests && chmod 700 /tests/test.sh && mkdir -p /app /srv /logs/verifier && chmod 700 /logs/verifier
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app

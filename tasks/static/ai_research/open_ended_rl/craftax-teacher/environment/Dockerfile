FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends bash git curl ripgrep tmux procps ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/build/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/build/requirements.txt && rm -rf /opt/build
# Craftax builds its texture cache on first use and writes it beside its code;
# build it now, while the package folder is still writable.
RUN /opt/venv/bin/python -c "from craftax.craftax.constants import load_all_textures; load_all_textures()"
# The environment, the learner and the training loop: readable, never writable.
COPY data/craftax_teacher/ /opt/craftax_teacher/craftax_teacher/
RUN echo /opt/craftax_teacher > /opt/venv/lib/python3.12/site-packages/craftax_teacher.pth \
 && useradd -m -u 10001 candidate \
 && mkdir -p /app/teacher /work \
 && chown -R candidate:candidate /app /work \
 && chmod -R a-w /opt/craftax_teacher
ENV PATH=/opt/venv/bin:$PATH XLA_PYTHON_CLIENT_PREALLOCATE=false
WORKDIR /app
CMD ["sleep", "infinity"]

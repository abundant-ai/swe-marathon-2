FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1 AS base
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 JAX_PLATFORMS=cpu JAX_ENABLE_X64=0
RUN apt-get update && apt-get install -y --no-install-recommends util-linux procps ripgrep less git \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN pip install -r /opt/requirements.txt && rm /opt/requirements.txt

FROM base AS builder
COPY sealed/ /build/app/
COPY kit/ /build/kit/
RUN cd /build/app \
    && PYTHONPATH=/build/app:/build/kit python -m refgame.kitcheck \
    && PYTHONPATH=/build/app python -m refgame.authoring /build/levels --seeds 1 2 3 4 5 6 \
    && cp -r refgame/assets /build/art \
    && python -m compileall -q -b refgame \
    && find refgame -name '*.py' -delete \
    && find . -name __pycache__ -prune -exec rm -rf {} +

FROM base
RUN useradd --uid 10001 --create-home dev && useradd --uid 10002 --system --no-create-home keeper
COPY --from=builder /build/app/ /opt/reference/app/
COPY --from=builder /build/levels/ /opt/ninefloors/levels/
COPY --from=builder /build/art/ /opt/ninefloors/art/
COPY kit/ /opt/ninefloors/
COPY docs/ /opt/ninefloors/docs/
COPY game.py /app/game/game.py
COPY start-reference reference-supervisor entrypoint.sh fsmaint-links /usr/local/sbin/
RUN echo /opt/ninefloors > /usr/local/lib/python3.11/site-packages/ninefloors.pth \
    && mkdir -p /opt/reference/data \
    && test -z "$(find /opt/reference/app -name '*.py' -print -quit)" \
    && chown -R keeper:keeper /opt/reference && chmod -R go-rwx /opt/reference \
    && chown -R root:root /opt/ninefloors && chmod -R a+rX,go-w /opt/ninefloors \
    && chown -R dev:dev /app && chown root:root /app /app/game && chmod 1777 /app && chmod 0777 /app/game \
    && chmod 0700 /usr/local/sbin/start-reference /usr/local/sbin/reference-supervisor \
        /usr/local/sbin/entrypoint.sh /usr/local/sbin/fsmaint-links \
    && git config --system --add safe.directory '*' \
    && setpriv --reuid dev --regid dev --clear-groups sh -c 'cd / && python -c "import ninefloors, numpy, jax, PIL"'
WORKDIR /app/game
ENTRYPOINT ["/usr/local/sbin/entrypoint.sh"]
CMD ["sleep", "infinity"]

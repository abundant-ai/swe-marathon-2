FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 JAX_PLATFORMS=cpu JAX_DISABLE_JIT=0 JAX_ENABLE_X64=0 JAX_THREEFRY_PARTITIONABLE=0 JAX_DEFAULT_PRNG_IMPL=threefry2x32
RUN useradd --create-home --uid 11000 --shell /bin/bash agent && install -d -o agent -g agent /app/game
COPY requirements.txt /opt/gamekit/requirements.txt
RUN pip install -r /opt/gamekit/requirements.txt
COPY kit/ /opt/gamekit/
COPY resources/ /opt/gamekit/book/
COPY rules.py /app/game/rules.py
RUN echo '/opt/gamekit' > /usr/local/lib/python3.11/site-packages/expedition.pth && ln -s /opt/gamekit/play-nine-floors /usr/local/bin/play-nine-floors && chown agent:agent /app/game/rules.py
WORKDIR /app/game
USER agent

FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 JAX_PLATFORMS=cpu JAX_DISABLE_JIT=0 JAX_ENABLE_X64=0 JAX_THREEFRY_PARTITIONABLE=0 JAX_DEFAULT_PRNG_IMPL=threefry2x32 SDL_VIDEODRIVER=dummy
ARG INCLUDE_VISION=1
COPY judge-requirements.txt weights.py /opt/model-build/
RUN if [ "$INCLUDE_VISION" = 1 ]; then python -m venv /opt/vision && /opt/vision/bin/pip install -r /opt/model-build/judge-requirements.txt && /opt/vision/bin/python /opt/model-build/weights.py && chmod 0700 /opt/weights; fi
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
RUN useradd --create-home --uid 11001 --shell /bin/bash player && install -d -m 0700 /tests /logs/verifier && install -d -m 0755 /app/game /opt/gamekit
COPY requirements.txt /opt/gamekit/requirements.txt
RUN pip install -r /opt/gamekit/requirements.txt
COPY kit/ /opt/gamekit/
RUN echo '/opt/gamekit' > /usr/local/lib/python3.11/site-packages/expedition.pth
COPY worker.py compiler.py /opt/gamekit/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY upstream.tar.gz /tests/upstream.tar.gz
RUN tar -xzf /tests/upstream.tar.gz -C /tests && chmod 0700 /tests /logs/verifier && chmod 0755 /tests/test.sh
WORKDIR /app/game

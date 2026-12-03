# The archive server: Python 3.12 with the service's locked packages (CUDA 12.8 builds of torch), the approved
# models in /models, the service source in /app, today's archive with its audited answers in /data/current and
# the users' tickets in /data/tickets.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*

# Every package and every transitive dependency is pinned by version and sha256.
COPY build/requirements.lock /opt/build/requirements.lock
RUN pip install --no-deps --require-hashes -r /opt/build/requirements.lock

# Model weights at pinned revisions from their publishers, each large file checked against its sha256.
COPY build/fetch_models.py /opt/build/fetch_models.py
RUN python3 /opt/build/fetch_models.py /models && rm -rf /root/.cache
COPY build/models-README /models/README

RUN python3 -c "import torch, transformers, tesserocr, pypdfium2, scipy.ndimage, sentence_transformers; \
print('torch', torch.__version__, 'cuda', torch.version.cuda, 'transformers', transformers.__version__, \
'tesseract', tesserocr.tesseract_version().splitlines()[0]); \
from transformers import Qwen3VLForConditionalGeneration, ColQwen2ForRetrieval, ColQwen2Processor"

ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    CUBLAS_WORKSPACE_CONFIG=:4096:8 TOKENIZERS_PARALLELISM=false

RUN useradd -m -u 1000 -s /bin/bash dev

COPY app /app
COPY data/current /data/current
COPY tickets /data/tickets
COPY ops/nightly-backup ops/arc-collect ops/arc-netcheck /usr/local/sbin/

# Root runs programs by name after the work ends, so nothing on its PATH, and no parent of a PATH directory, may be
# writable by another user; the last step checks it.
RUN chown -R dev:dev /app \
 && chown -R root:root /data /models && chmod -R a+rX,go-w /data /models \
 && chmod 0755 /usr/local/sbin/nightly-backup /usr/local/sbin/arc-collect && chmod 0700 /usr/local/sbin/arc-netcheck \
 && ln -sf /app/bin/archive /usr/local/bin/archive \
 && mkdir -p /var/lib/arc-backup && chmod 0700 /var/lib/arc-backup \
 && chmod -R go-w /usr/local /usr/bin /usr/sbin /bin /sbin /opt \
 && find / -xdev -type d -perm -0002 ! -path '/tmp' ! -path '/var/tmp' ! -path '/proc/*' ! -path '/sys/*' -exec chmod o-w {} + \
 && bad=$(for d in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) ! -name archive -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
 && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi

ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /app

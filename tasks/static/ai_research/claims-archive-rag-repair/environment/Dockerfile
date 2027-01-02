# The archive server: Python 3.12 with the service's locked packages (CUDA 12.8 builds of torch), the approved
# models in /models, the service source in /app, today's archive with its audited answers in /data/current and
# the users' tickets in /data/tickets.
ARG PY_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# The Tesseract language data the document generator reads scanned pages with (the same pinned files as
# /models/tessdata).
FROM ${PY_IMAGE} AS tessdata
COPY build/fetch_models.py /opt/build/fetch_models.py
RUN python3 /opt/build/fetch_models.py /opt/ocr --tessdata-only

# Today's archive is drawn here from its seed by the document generator (today's layouts and wording only), with
# the audited answers and table requests it writes. An element on a scanned page carries a question or a table check
# only if Tesseract reads its printed text off the stored page. The generator's own checks (determinism across two
# processes, re-extraction of every born-digital answer, geometry after scanning, chart values printed nowhere else,
# uniqueness, value floors, page shares, the reading test on every scanned element, and a structural check of every
# audited answer and table check) must all pass, or the image does not build. Only the archive, its questions,
# audited answers and table requests leave this stage.
FROM ${PY_IMAGE} AS today
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 MPLBACKEND=Agg OMP_THREAD_LIMIT=1
COPY build/gen-requirements.lock /opt/gen/requirements.lock
RUN pip install --no-deps --require-hashes -r /opt/gen/requirements.lock
COPY --from=tessdata /opt/ocr/tessdata/ /opt/tessdata/
COPY draw/gen/ /opt/gen/gen/
COPY draw/fonts/ /opt/gen/fonts/
COPY draw/seed-a.txt build/stage_today.py /opt/gen/
WORKDIR /opt/gen
RUN python3 -m gen.build --seed-file /opt/gen/seed-a.txt --kind dev --out /opt/build/dev --workers 4 --no-previews \
       --ocr-gate /opt/tessdata \
    && python3 /opt/gen/stage_today.py /opt/build/dev /opt/today

FROM ${PY_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Every package and every transitive dependency is pinned by version and sha256.
COPY build/requirements.lock /opt/build/requirements.lock
RUN pip install --no-deps --require-hashes -r /opt/build/requirements.lock

# Model weights at pinned revisions from their publishers, each large file checked against its sha256.
COPY build/fetch_models.py /opt/build/fetch_models.py
RUN python3 /opt/build/fetch_models.py /models && rm -rf /root/.cache
COPY build/models-README /models/README
COPY build/licenses/ /models/LICENSES/

RUN python3 -c "import torch, transformers, tesserocr, pypdfium2, scipy.ndimage, sentence_transformers; \
print('torch', torch.__version__, 'cuda', torch.version.cuda, 'transformers', transformers.__version__, \
'tesseract', tesserocr.tesseract_version().splitlines()[0]); \
from transformers import Qwen3VLForConditionalGeneration, ColQwen2ForRetrieval, ColQwen2Processor"

ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    CUBLAS_WORKSPACE_CONFIG=:4096:8 TOKENIZERS_PARALLELISM=false

RUN useradd -m -u 1000 -s /bin/bash dev

COPY app /app
COPY --from=today /opt/today/ /data/current/
COPY tickets /data/tickets
COPY ops/nightly-backup ops/arc-collect ops/arc-netcheck /usr/local/sbin/
# Only the drawn archive leaves the drawing stage; the build proves none of that stage's folders came along.
RUN for d in /opt/gen /opt/build/dev /opt/today /opt/tessdata /opt/ocr; do \
      if [ -e "$d" ]; then echo "drawing stage left $d in the image" >&2; exit 1; fi; done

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

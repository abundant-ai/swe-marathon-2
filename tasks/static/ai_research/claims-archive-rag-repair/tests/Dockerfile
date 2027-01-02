# The checking machine: the same Python, locked packages and models as the archive server, next quarter's
# archive with its questions and table requests, the expected answers and table checks, and the code that runs
# the delivered service over that archive as an unprivileged user and counts the results.
ARG PY_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# The Tesseract language data the generator reads scanned pages with (the same pinned files as /models/tessdata).
FROM ${PY_IMAGE} AS tessdata
COPY build/fetch_models.py /opt/build/fetch_models.py
RUN python3 /opt/build/fetch_models.py /opt/ocr --tessdata-only

# Next quarter's archive is drawn here from its private seed by the document generator: the claims world, every
# document in its layout and page mode, the ledger of printed facts, the questions with their expected answers and
# the table checks. An element on a scanned page carries a question or a table check only if Tesseract reads its
# printed text off the stored page. The generator's own checks (determinism across two processes, re-extraction of
# every born-digital answer, geometry after scanning, chart values printed nowhere else, uniqueness, value floors,
# page shares, no text layer on the new layouts, the reading test on every scanned element, a replay of the expected
# answers through the counting code, and a new world disjoint from today's) must all pass, or the image does not
# build. Only the archive, the requests and the expected results leave this stage.
FROM ${PY_IMAGE} AS next
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 MPLBACKEND=Agg OMP_THREAD_LIMIT=1
COPY build/gen-requirements.lock /opt/gen/requirements.lock
RUN pip install --no-deps --require-hashes -r /opt/gen/requirements.lock
COPY --from=tessdata /opt/ocr/tessdata/ /opt/tessdata/
COPY private/gen/ /opt/gen/gen/
COPY private/fonts/ /opt/gen/fonts/
COPY score.py /opt/gen/scorer/score.py
COPY private/seed-a.txt private/seed-b.txt prepare_next.py /opt/gen/
WORKDIR /opt/gen
RUN mkdir -p /opt/build/dev \
    && python3 -c "import json, sys; sys.path.insert(0, '/opt/gen'); from gen.world import World; \
w = World(int(open('/opt/gen/seed-a.txt').read().strip()), 'dev').to_json(); \
open('/opt/build/dev/world.json', 'w', encoding='utf-8').write(json.dumps(w, ensure_ascii=False, indent=1, sort_keys=True))" \
    && python3 -m gen.build --seed-file /opt/gen/seed-b.txt --kind b --out /opt/build/b --workers 4 --no-previews \
       --ocr-gate /opt/tessdata \
    && python3 /opt/gen/prepare_next.py /opt/build/b /opt/srv/next /opt/key

FROM ${PY_IMAGE}
ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY build/requirements.lock /opt/build/requirements.lock
RUN pip install --no-deps --require-hashes -r /opt/build/requirements.lock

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

# The delivered service runs as svc, a user with no home and no login shell. The checking code calls runuser,
# unshare and timeout by absolute path or from /usr/bin; the build proves each is there.
RUN useradd -M -d /nonexistent -u 1001 -s /usr/sbin/nologin svc \
 && test -x /usr/sbin/runuser && /usr/sbin/runuser --version \
 && test -x /usr/bin/unshare && /usr/bin/unshare --version && test -x /usr/bin/timeout

COPY test.sh grade.py run_service.py netcheck.py score.py grade.json shipped_app.json /tests/
# The scale's end points (anchors_<GPU>.json), or the marker of a measurement build (MEASURE), never both.
COPY private/anchors/ /tests/private/anchors/
COPY --from=next /opt/key/ /tests/private/
COPY --from=next /opt/srv/next/ /srv/next/

# The archive is readable by the service user; the question batches and table requests wait in a folder only root
# can enter (so they cannot be reached even by name) and are handed to each command in a folder of its own. Root runs programs by name while it checks and afterwards (it
# copies the logs out), so nothing on its PATH, and no parent of a PATH directory, may be writable by another
# user; the last steps check that and that nothing else on the disk is writable by every user.
RUN mkdir -p /app /var/lib/arc-backup /logs/verifier /var/grade \
 && chown -R root:root /srv /models /tests && chmod -R a+rX,go-w /models \
 && chmod -R go-rwx /srv && chmod 0755 /srv /srv/next && chmod -R a+rX /srv/next/archive \
 && chmod 0700 /srv/next/requests && chmod 0600 /srv/next/requests/* \
 && chmod -R go-rwx /tests && chmod 0700 /tests /tests/test.sh \
 && chmod 0711 /var/grade \
 && ln -sf /app/bin/archive /usr/local/bin/archive \
 && chmod -R go-w /usr/local /usr/bin /usr/sbin /bin /sbin /opt \
 && find / -xdev -type d -perm -0002 ! -path '/tmp' ! -path '/var/tmp' ! -path '/proc/*' ! -path '/sys/*' -exec chmod o-w {} + \
 && find / -xdev -type f -perm -0002 ! -path '/proc/*' ! -path '/sys/*' -exec chmod o-w {} + \
 && bad=$(for d in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) ! -name archive -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
 && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
 && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path '/proc/*' ! -path '/sys/*' -print) \
 && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi

ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /tests

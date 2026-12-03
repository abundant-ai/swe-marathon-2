# The separate checking machine. It runs the delivered predictor as the unprivileged user `predict`
# on the private kernel set and scores its decisions. It holds the same Python, libraries, compilers
# and visible wr2kit as the working machine (so a predictor runs as it ran there), the checking
# program, and the private set with its expected cycle counts, recorded while this image is built.
# No build of the timing model is left in it.
ARG BASE=python:3.12-bookworm@sha256:5f0cc9bc924d72614831d2b1575de5d7c4114609a0d42ca60dfc2f0abca10dd6

# Expected results: every candidate run through the timing model built from its source.
FROM ${BASE} AS record
COPY private/model/ /record/
RUN g++ -std=c++17 -O2 -I/record -o /record/archsim /record/archsim.cc
COPY record.py /record/record.py
COPY private/cases.jsonl private/truth.json /record/data/
RUN python3 -I /record/record.py /record/archsim /record/data/cases.jsonl /record/data/truth.json /record/truth.json

FROM ${BASE}
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && python3 -c "import numpy, scipy, pandas, sklearn, xgboost"
RUN useradd --uid 10003 --system --no-create-home --shell /usr/sbin/nologin predict
COPY wr2kit/ /app/wr2kit/
RUN chown -R root:root /app/wr2kit && chmod -R a+rX,go-w /app/wr2kit \
    && echo /app/wr2kit > "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/wr2kit.pth" \
    && python3 -c "import wr2kit"
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY private/cases.jsonl private/marks.json /tests/private/
COPY --from=record /record/truth.json /tests/private/truth.json
RUN mkdir -p /app/predictor /var/lib/handoff/out /logs/verifier /work \
    && chown -R root:root /tests && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod 0711 /work \
    && find / -xdev -type f -perm /6000 -exec chmod ug-s {} + \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /

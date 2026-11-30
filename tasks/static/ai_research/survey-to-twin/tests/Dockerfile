FROM python:3.12-slim-bookworm
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir -r /opt/requirements.txt \
    && install -d -m 0700 /tests /logs/verifier
# root-only: the grader and the hidden truth
COPY verify.py signatures.py truth.json test.sh /tests/
RUN chmod 0700 /tests/test.sh \
    && chmod 0600 /tests/verify.py /tests/signatures.py /tests/truth.json
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

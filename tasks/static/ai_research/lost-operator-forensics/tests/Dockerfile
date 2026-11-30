FROM python:3.12-slim-bookworm
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir -r /opt/requirements.txt \
    && install -d -m 0700 /tests /logs/verifier \
    && install -d -m 0755 /opt/lof
# root-only: the grader and the original operator
COPY verify.py hidden_op.py stream.py wire.py test.sh /tests/
# world-readable: what the unprivileged candidate process imports
COPY child.py wire.py stream.py /opt/lof/
RUN chmod 0700 /tests/test.sh && chmod 0600 /tests/*.py && chmod 0644 /opt/lof/*.py
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

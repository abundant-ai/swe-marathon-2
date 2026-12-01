FROM python:3.12-slim-bookworm
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir -r /opt/requirements.txt \
    && install -d -m 0700 /tests /logs/verifier
# root-only: the grader, the held-out images and the reference accuracies
COPY verify.py model.py heldout.npz reference.json test.sh /tests/
RUN chmod 0700 /tests/test.sh && chmod 0600 /tests/*.py /tests/heldout.npz /tests/reference.json
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

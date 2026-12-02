FROM python:3.12-slim-bookworm
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install torch==2.15.0 numpy==2.2.6
# The protocol is readable by the unprivileged user that runs the submitted learner; the test
# images, the reference anchors and the grader are root-only.
COPY protocol.py /opt/protocol/protocol.py
COPY verify.py reference.json test.sh /tests/
COPY private /tests/private
RUN chmod -R a+rX /opt/protocol && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && mkdir -p /logs/verifier
WORKDIR /app

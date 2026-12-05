FROM python:3.12-slim-trixie@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217
WORKDIR /tests
COPY grade_artifacts.py readout.py navigation_format.py test.sh /tests/
COPY edition /tests/edition/
COPY edition.sha256 /tests/edition.sha256
RUN install -d -m 0700 /var/lib/table-handoff /logs/verifier && chmod 0700 /tests/test.sh && chmod -R go-rwx /tests
ENV PYTHONDONTWRITEBYTECODE=1

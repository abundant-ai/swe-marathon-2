FROM python:3.12-slim-bookworm
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir -r /opt/requirements.txt \
    && useradd --uid 10001 --create-home --user-group candidate \
    && install -d /app
COPY resources/ /app/
COPY data/new_categories.npz /app/new_categories.npz
# The runner may hand /app to root when it mounts the workdir, so do not rely on ownership:
# /app is sticky and world-writable, and the shipped inputs are read-only for everyone.
RUN chown -R root:root /app && chmod 1777 /app \
    && chmod 0444 /app/model.py /app/base.safetensors /app/new_categories.npz \
    && chmod 0555 /app/timer.sh
WORKDIR /app

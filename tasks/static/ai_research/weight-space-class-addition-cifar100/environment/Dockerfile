# The candidate's sandbox: Python with numpy and PyTorch (CUDA build), the fixed network, the starting weights
# and the labelled images of the new classes. iptables is preinstalled for the no-network guard.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends procps iptables && rm -rf /var/lib/apt/lists/*
RUN pip install numpy==2.2.6 torch==2.15.0
COPY app/ /app/
COPY data/start.pt data/new_classes.npz /app/inputs/
RUN chmod -R a+rX,a-w /app/model.py /app/classes.json /app/inputs \
 && mkdir -p /app/submission /app/work && chmod 0777 /app/submission /app/work
WORKDIR /app

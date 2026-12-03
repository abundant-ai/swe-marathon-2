# The candidate's sandbox: Python with numpy and PyTorch (CUDA build), the fixed protocol, the base learner
# and the CIFAR-100 training images. iptables is preinstalled for the no-network guard.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends procps iptables && rm -rf /var/lib/apt/lists/*
RUN pip install numpy==2.2.6 torch==2.15.0
COPY app/ /app/
COPY data/cifar100_train.npz /app/data/cifar100_train.npz
RUN chmod -R a+rX,a-w /app/protocol.py /app/base_learner.py /app/data \
 && mkdir -p /app/submission /app/work && chmod 0777 /app/submission /app/work
WORKDIR /app

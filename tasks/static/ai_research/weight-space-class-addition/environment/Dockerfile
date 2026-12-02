FROM python:3.12-slim-bookworm
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install torch==2.15.0 numpy==2.2.6
COPY app/ /app/
COPY data/cifar10_train.npz /app/data/cifar10_train.npz
RUN chmod -R a+rX,a-w /app/protocol.py /app/base_learner.py /app/data \
    && mkdir -p /app/submission /app/work && chmod 0777 /app/submission /app/work
WORKDIR /app

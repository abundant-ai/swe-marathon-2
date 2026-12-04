FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends blender xvfb xauth xdotool scrot python3 python3-pil ca-certificates git curl procps tmux ffmpeg && rm -rf /var/lib/apt/lists/*
RUN useradd -m -s /bin/bash artist && install -d -o artist -g artist /app /app/references
COPY references/ /app/references/
WORKDIR /app

# Dedicated separate verifier image for opencode-rebuild (OpenCode 2.6.6, MIT).
# Ships stock unmodified OpenCode 2.6.6 in root-only /opt/gold/bin/opencode,
# private 16-family case manifest in root-only /data, Playwright Chromium,
# cua-verifier[logfire] + isolated XFCE/Xephyr desktop stack, and identical
# candidate build toolchains (Bun 1.4.4, Node 24, Rust, Go, Python 3, C/C++).

FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld cmake pkg-config git ca-certificates curl unzip xz-utils \
      python3 python3-dev python3-venv python3-pip \
      rustc cargo golang \
      ripgrep sqlite3 libsqlite3-dev tmux procps binutils iptables iproute2 util-linux jq \
      xvfb xserver-xephyr xfce4 xfce4-terminal xterm openbox dbus-x11 fonts-dejavu-core \
      wmctrl xdotool x11-utils x11-xserver-utils xrestop imagemagick \
    && rm -rf /var/lib/apt/lists/*

# Install Bun 1.4.4 and Node.js 24 LTS globally (matching linux/amd64 agent image toolchains)
RUN test "$(dpkg --print-architecture)" = "amd64" \
    && curl -fsSL https://bun.sh/install | BUN_INSTALL=/usr/local bash -s "bun-v1.4.4" \
    && curl -fsSL "https://nodejs.org/dist/v24.12.0/node-v24.12.0-linux-x64.tar.xz" -o /tmp/node.tar.xz \
    && tar --no-same-owner --no-same-permissions -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 \
    && rm -f /tmp/node.tar.xz \
    && chown root:root /usr /usr/local /usr/local/bin \
    && chmod 0755 /usr /usr/local /usr/local/bin \
    && bun --version && node --version

# Install Playwright + Chromium (explicit Debian Trixie libs) in world-readable path for Web UI & CUA uid 10001
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update && apt-get install -y --no-install-recommends \
      libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libdbus-1-3 \
      libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
      libasound2t64 libpango-1.0-0 libcairo2 libatspi2.0-0 libxshmfence1 \
      fonts-liberation fonts-unifont \
    && pip3 install --no-cache-dir --break-system-packages playwright==1.52.0 \
    && playwright install chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*

# Shared repository CUA verifier runtime (pinned release)
RUN python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
    "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.4/cua_verifier-0.1.4-py3-none-any.whl"

# Isolated unprivileged worker UIDs
RUN useradd -M -u 10001 -s /bin/bash sub \
    && useradd -M -u 10002 -s /bin/bash inspector \
    && useradd -M -u 10003 -s /bin/bash sub2 \
    && useradd -M -u 10004 -s /bin/bash sub3 \
    && useradd -M -u 10005 -s /bin/bash sub4

# Install stock unmodified OpenCode v2.6.6 (linux/amd64) into root-only /opt/gold/bin/opencode
RUN set -eux; \
    ARCH="$(dpkg --print-architecture)"; \
    test "${ARCH}" = "amd64" || { echo "opencode-rebuild verifier targets linux/amd64 only (got ${ARCH})" >&2; exit 1; }; \
    TAR=opencode-linux-x64.tar.gz; \
    SHA=66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e; \
    curl -fsSL "https://github.com/anomalyco/opencode/releases/download/v2.6.6/${TAR}" -o "/tmp/${TAR}"; \
    echo "${SHA}  /tmp/${TAR}" | sha256sum -c -; \
    mkdir -p /opt/gold/bin; \
    tar -xzf "/tmp/${TAR}" -C /opt/gold/bin; \
    rm -f "/tmp/${TAR}"; \
    /opt/gold/bin/opencode --version

# Root-only private cases and verifier code
RUN apt-get update && apt-get install -y --no-install-recommends xauth \
    && rm -rf /var/lib/apt/lists/*
COPY data/cases /data/cases
COPY test.sh verify.py /tests/
COPY verifier /tests/verifier
COPY cua /tests/cua
RUN chown -R root:root /opt/gold /data /tests \
    && chmod -R go-rwx /opt/gold /data /tests \
    && chmod 0700 /tests/test.sh /tests/cua/cua_stage.sh /tests/cua/inspect.py /tests/cua/make_projects.py

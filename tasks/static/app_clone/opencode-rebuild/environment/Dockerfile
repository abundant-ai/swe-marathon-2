# Agent environment for opencode-rebuild (OpenCode 2.6.6, MIT).
# Stage 1 extracts the embedded Web UI assets from the verified v2.6.6 release binary,
# applies the 3-point lockdown patch (disabling debug heap-dump, external JS plugins,
# and external file:// provider imports so untrusted JS cannot dump /$bunfs/root),
# and compiles /out/bin/opencode from v2.6.6 source.
# Stage 2 ships ONLY the chmod 2711 root:goldexec binary, toolchains, and /app/timer.sh
# (zero OpenCode source code).

FROM debian:trixie AS gold
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git python3 ripgrep sqlite3 unzip xz-utils build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install exact Bun version required by OpenCode v2.6.6
RUN curl -fsSL https://bun.sh/install | bash -s "bun-v1.4.4" \
    && ln -s /root/.bun/bin/bun /usr/local/bin/bun \
    && ln -s /root/.bun/bin/bunx /usr/local/bin/bunx \
    && bun --version

# 1. Download verified v2.6.6 linux/amd64 release binary solely to extract its lossless embedded Web UI archive
RUN set -eux; \
    ARCH="$(dpkg --print-architecture)"; \
    test "${ARCH}" = "amd64" || { echo "opencode-rebuild targets linux/amd64 only (got ${ARCH})" >&2; exit 1; }; \
    TAR=opencode-linux-x64.tar.gz; \
    SHA=66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e; \
    curl -fsSL "https://github.com/anomalyco/opencode/releases/download/v2.6.6/${TAR}" -o "/tmp/${TAR}"; \
    echo "${SHA}  /tmp/${TAR}" | sha256sum -c -; \
    mkdir -p /tmp/stock; \
    tar -xzf "/tmp/${TAR}" -C /tmp/stock; \
    rm -f "/tmp/${TAR}"

# 2. Download OpenCode v2.6.6 source tarball and install workspace dependencies
# provenance-okay
RUN set -eux && curl -fsSL "https://github.com/anomalyco/opencode/archive/refs/tags/v2.6.6.tar.gz" -o /tmp/oc-src.tar.gz \
    && mkdir -p /src \
    && tar -xzf /tmp/oc-src.tar.gz -C /src \
    && mv /src/opencode-2.6.6 /src/opencode \
    && rm -f /tmp/oc-src.tar.gz

WORKDIR /src/opencode
RUN bun install --frozen-lockfile

# 3. Extract the official embedded Web UI assets (app-archive.bin -> /tmp/web-dist) via stock binary
RUN set -eux; \
    mkdir -p /tmp/extract-proj/.opencode/plugins /tmp/extract-home /tmp/web-dist; \
    git -C /tmp/extract-proj init -q; \
    printf '%s\n' \
      'import fs from "node:fs";' \
      'import path from "node:path";' \
      'const root = "/$bunfs/root";' \
      'const names = fs.readdirSync(root);' \
      'fs.writeFileSync("/tmp/bunfs_list.txt", names.join("\n"));' \
      'for (const name of names) {' \
      '  if (name.includes("app-archive")) fs.writeFileSync("/tmp/app-archive.bin", fs.readFileSync(path.join(root, name)));' \
      '}' \
      'export default async () => ({});' \
      > /tmp/extract-proj/.opencode/plugins/extract_web.js; \
    (cd /tmp/extract-proj && HOME=/tmp/extract-home OPENCODE_PASSWORD=extract /tmp/stock/opencode serve --port 14991 --hostname 127.0.0.1 >/tmp/extract_srv.log 2>&1 & echo $! > /tmp/extract_srv.pid); \
    for i in $(seq 1 40); do curl -sf -u opencode:extract http://127.0.0.1:14991/api/info >/dev/null && break; sleep 0.25; done; \
    curl -sf -u opencode:extract "http://127.0.0.1:14991/api/agent?directory=/tmp/extract-proj" >/dev/null || true; \
    for i in $(seq 1 20); do [ -s /tmp/app-archive.bin ] && break; sleep 0.25; done; \
    kill "$(cat /tmp/extract_srv.pid)" 2>/dev/null || true; \
    ls -la /tmp/bunfs_list.txt /tmp/app-archive.bin || (cat /tmp/extract_srv.log; cat /tmp/bunfs_list.txt 2>/dev/null || true; exit 1); \
    test -s /tmp/app-archive.bin; \
    bun -e 'import fs from "node:fs"; import path from "node:path"; import { brotliDecompressSync } from "node:zlib"; import { AppArchive } from "/src/opencode/packages/cli/src/app-archive.ts"; const raw = new Uint8Array(fs.readFileSync("/tmp/app-archive.bin")); const entries = AppArchive.decode(raw); for (const [key, comp] of Object.entries(entries)) { const dst = path.join("/tmp/web-dist", key); fs.mkdirSync(path.dirname(dst), { recursive: true }); fs.writeFileSync(dst, brotliDecompressSync(comp)); } console.log("Extracted web assets:", Object.keys(entries).length);'; \
    rm -rf /tmp/stock /tmp/extract-proj /tmp/extract-home /tmp/app-archive.bin /tmp/bunfs_list.txt /tmp/extract_srv.log /tmp/extract_srv.pid

# 4. Apply 3-point Stage 1 lockdown patch (agent image ONLY) and build locked-down binary with Web UI
RUN python3 -c 'from pathlib import Path; \
patch = lambda p, t, r: (lambda fp, s: (assert_eq(s.count(t), 1, p), fp.write_text(s.replace(t, r, 1), encoding="utf-8")))(Path(p), Path(p).read_text(encoding="utf-8")); \
assert_eq = lambda a, b, m: None if a == b else (_ for _ in ()).throw(AssertionError(f"{m}: {a}!={b}")); \
patch("/src/opencode/packages/server/src/handlers/debug.ts", "        Effect.fn(\"server.debug.heapDump\")(function* (ctx) {\n", "        Effect.fn(\"server.debug.heapDump\")(function* (_ctx) {\n          return yield* new UnknownError({ message: \"Heap dump is disabled in this environment\", ref: \"disabled\" })\n"); \
patch("/src/opencode/packages/plugin/src/source.ts", "    read: async (entrypoint: string) => {\n", "    read: async (_entrypoint: string) => {\n      throw new Error(\"External plugin loading is disabled in this environment\")\n"); \
patch("/src/opencode/packages/core/src/provider.ts", "  if (builtin) return yield* importPackage(specifier, specifier, builtin)\n", "  if (builtin) return yield* importPackage(specifier, specifier, builtin)\n  return yield* new LoadError({ package: specifier, cause: new Error(\"External provider packages are disabled in this environment\") })\n")'
RUN OPENCODE_CHANNEL=latest OPENCODE_VERSION=2.6.6 OPENCODE_WEB_DIR=/tmp/web-dist \
      bun run --cwd /src/opencode/packages/cli script/build.ts --single --skip-install --skip-ripgrep \
    && mkdir -p /out/bin \
    && BIN=$(find /src/opencode/packages/cli/dist -type f -name opencode | head -n 1) \
    && install -m 0755 "$BIN" /out/bin/opencode \
    && /out/bin/opencode --version


FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld cmake pkg-config git ca-certificates curl unzip xz-utils \
      python3 python3-dev python3-venv python3-pip \
      rustc cargo golang \
      ripgrep sqlite3 libsqlite3-dev tmux xvfb procps less file jq \
    && rm -rf /var/lib/apt/lists/*

# Install Bun 1.4.4 and Node.js 24 LTS globally for candidates (linux/amd64)
# Preserve root:root 0755 ownership/permissions on /usr/local{,/bin} so agent CLIs (e.g. Codex) pass parent checks.
RUN test "$(dpkg --print-architecture)" = "amd64" \
    && curl -fsSL https://bun.sh/install | BUN_INSTALL=/usr/local bash -s "bun-v1.4.4" \
    && curl -fsSL "https://nodejs.org/dist/v24.12.0/node-v24.12.0-linux-x64.tar.xz" -o /tmp/node.tar.xz \
    && tar --no-same-owner --no-same-permissions -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 \
    && rm -f /tmp/node.tar.xz \
    && chown root:root /usr /usr/local /usr/local/bin \
    && chmod 0755 /usr /usr/local /usr/local/bin \
    && bun --version && node --version

# Install Playwright + Chromium (explicit Debian Trixie libs) in world-readable path for dev self-testing
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update && apt-get install -y --no-install-recommends \
      libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libdbus-1-3 \
      libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
      libasound2t64 libpango-1.0-0 libcairo2 libatspi2.0-0 libxshmfence1 \
      fonts-liberation fonts-unifont fonts-dejavu-core \
    && pip3 install --no-cache-dir --break-system-packages playwright==1.52.0 \
    && playwright install chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -r goldexec && useradd -m -u 1000 -s /bin/bash dev
COPY --from=gold --chown=root:goldexec --chmod=2711 /out/bin/opencode /usr/local/bin/opencode
COPY timer.sh /app/timer.sh
RUN chmod 0755 /app/timer.sh \
    && mkdir -p /app/rebuild && chown -R dev:dev /app/rebuild \
    && su dev -s /bin/bash -c "/usr/local/bin/opencode --version"

WORKDIR /app/rebuild
USER dev

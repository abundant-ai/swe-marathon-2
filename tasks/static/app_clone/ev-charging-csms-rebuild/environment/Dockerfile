# The working machine: Python 3.12 with the OCPP and HTTP packages the team uses, the OCPP 1.6, OCPP 2.0.1 and
# OCPI 2.2.1 standards, the operator's rule book and API, the integration lab's player and its recordings, and an
# empty /app/switchyard for the new back office. Every fetched file is pinned by its sha256.
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70

# Python packages, installed into the system interpreter (PyPI files, as published).
ADD --checksum=sha256:0e452c14c21e2995431334ce1513d5ad8246ecb5c8fb90ed4143e2ecdd9e2845 \
    https://files.pythonhosted.org/packages/7e/5d/9eb35db3947f816c8edd3b99cb94911796aae8a6dbc8d0a5befdea7989f6/ocpp-2.1.0-py3-none-any.whl /tmp/wheels/ocpp-2.1.0-py3-none-any.whl
ADD --checksum=sha256:d489f15263b8d200f8387e64b4c3a75f06629559fb73deb8fdfb525f2dab50ce \
    https://files.pythonhosted.org/packages/69/90/f63fb5873511e014207a475e2bb4e8b2e570d655b00ac19a9a0ca0a385ee/jsonschema-4.26.0-py3-none-any.whl /tmp/wheels/jsonschema-4.26.0-py3-none-any.whl
ADD --checksum=sha256:c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309 \
    https://files.pythonhosted.org/packages/64/b4/17d4b0b2a2dc85a6df63d1157e028ed19f90d4cd97c36717afef2bc2f395/attrs-26.1.0-py3-none-any.whl /tmp/wheels/attrs-26.1.0-py3-none-any.whl
ADD --checksum=sha256:98802fee3a11ee76ecaca44429fda8a41bff98b00a0f2838151b113f210cc6fe \
    https://files.pythonhosted.org/packages/41/45/1a4ed80516f02155c51f51e8cedb3c1902296743db0bbc66608a0db2814f/jsonschema_specifications-2025.9.1-py3-none-any.whl /tmp/wheels/jsonschema_specifications-2025.9.1-py3-none-any.whl
ADD --checksum=sha256:381329a9f99628c9069361716891d34ad94af76e461dcb0335825aecc7692231 \
    https://files.pythonhosted.org/packages/2c/58/ca301544e1fa93ed4f80d724bf5b194f6e4b945841c5bfd555878eea9fcb/referencing-0.37.0-py3-none-any.whl /tmp/wheels/referencing-0.37.0-py3-none-any.whl
ADD --checksum=sha256:addeda51556dac7c1a2f14cda62db8b621cd12afba3091d03a96c72932387eab \
    https://files.pythonhosted.org/packages/1d/6d/b26eb1e75395925b3a142ed351cbed2ec8212f5c9d937aee3df32c701baa/rpds_py-2026.9.1-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl /tmp/wheels/rpds_py-2026.9.1-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
ADD --checksum=sha256:481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8 \
    https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl /tmp/wheels/typing_extensions-4.16.0-py3-none-any.whl
ADD --checksum=sha256:9ae1429ee9e52b139167ed0169757806a27ed7307e942e8c62037a9184e9843b \
    https://files.pythonhosted.org/packages/cb/18/6229d6583031ca81d092a0cd887a13a57b402fb555acc323d39b45967eb7/websockets-17.4-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl /tmp/wheels/websockets-17.4-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl
ADD --checksum=sha256:20f085697d7e911f1f73c43ed03fafbed1e7121797e2eb5428efa80398060584 \
    https://files.pythonhosted.org/packages/da/e4/aa172eb534b7f02f1f8ff1c3213347eaf3cf218db91a727c6863c22f1035/aiohttp-3.14.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl /tmp/wheels/aiohttp-3.14.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ADD --checksum=sha256:1fb8c1a3480c130c3a6422d5f16f3cad6552bf08c2089dd288ba7134649183b5 \
    https://files.pythonhosted.org/packages/43/50/6bd8600b4843f0a9d939e0cc0f4160f4c727bd6c69e4f7e294a1caa93db8/multidict-7.2.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl /tmp/wheels/multidict-7.2.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ADD --checksum=sha256:494a5952b1c597ba44e0e78113a7266e656b9794eec897b19ead706bd7074383 \
    https://files.pythonhosted.org/packages/6a/bd/d91c5e39f490a49df14320f4e8c80161cfcce09f1e2cde1edd16a551abb3/frozenlist-1.8.0-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl /tmp/wheels/frozenlist-1.8.0-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl
ADD --checksum=sha256:2814ecd8e818f487bee4b0f921bc4d1c176cc5fc71ac0f072d0fa67eda4ac14b \
    https://files.pythonhosted.org/packages/85/9f/83a07b6ec0e043c050cfdd35fb0cf1b7897b91d554d6eea293740309afe7/propcache-0.5.4-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl /tmp/wheels/propcache-0.5.4-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ADD --checksum=sha256:c6f117789d22dce188e5754e8bc65b7e6ebf8cb73963b9fa761f672a5883769d \
    https://files.pythonhosted.org/packages/bc/7b/ca212cbe170ac8b96e45317ecbcf9c3c3ecf0cdec98d5b088a9c4088929b/yarl-1.25.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl /tmp/wheels/yarl-1.25.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ADD --checksum=sha256:9243213661e29250eb41368e5daa826fc017156c3b8a11440826b2e3ed376472 \
    https://files.pythonhosted.org/packages/71/43/1947f06babed6b3f1d7f38b0c767f52df66bfb2bc10b468c4a7de9eceff2/aiohappyeyeballs-2.7.1-py3-none-any.whl /tmp/wheels/aiohappyeyeballs-2.7.1-py3-none-any.whl
ADD --checksum=sha256:053243f8b92b990551949e63930a839ff0cf0b0ebbe0597b0f3fb19e1a0fe82e \
    https://files.pythonhosted.org/packages/fb/76/641ae371508676492379f16e2fa48f4e2c11741bd63c48be4b12a6b09cba/aiosignal-1.4.0-py3-none-any.whl /tmp/wheels/aiosignal-1.4.0-py3-none-any.whl
ADD --checksum=sha256:ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c \
    https://files.pythonhosted.org/packages/58/a2/bb081bab032533a855d44de1d56f8e8426114ff1ba5d1f07a438a0a654f8/idna-3.20-py3-none-any.whl /tmp/wheels/idna-3.20-py3-none-any.whl
ADD --checksum=sha256:0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec \
    https://files.pythonhosted.org/packages/0a/66/9a06c2227fedfd4919f0eaaa8b94377d9730882a7e4f95823c9a331ab5e1/tzdata-2026.6-py2.py3-none-any.whl /tmp/wheels/tzdata-2026.6-py2.py3-none-any.whl
ADD --checksum=sha256:04c5680d4b4cfa04ab505b09393fc949860c34a4dad6565284d11a2f5c3ce8b1 \
    https://files.pythonhosted.org/packages/5b/ef/11ed995bd10a1632f7fea3da38ae8d42bc3ccc5b9969fe04d8620c844408/pypdf-7.1.1-py3-none-any.whl /tmp/wheels/pypdf-7.1.1-py3-none-any.whl
RUN python3 -m pip install --no-cache-dir --no-index --no-deps /tmp/wheels/*.whl \
    && rm -rf /tmp/wheels \
    && python3 -c "import ocpp, websockets, aiohttp, jsonschema, tzdata, pypdf"

# The standards, unmodified (CC BY-ND 4.0): OCPP from the mobilityhouse/ocpp repository at a fixed commit, OCPI
# from its 2.2.1 release. Sources, licences and checksums: docs/ATTRIBUTION.txt.
ADD --checksum=sha256:2dff43381502ca107b788d6aaeacc8ba329ff97a0e6dbc85401cec7d8ad7bd45 \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v16/ocpp-1.6%20edition%202.pdf /app/docs/standards/ocpp-1.6-edition-2.pdf
ADD --checksum=sha256:fa1e99a8ee25f2eeb3855dd7bbfc26c5622800729d3bbd2e5d998571b3d632a8 \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v16/ocpp-1.6-errata-sheet.pdf /app/docs/standards/ocpp-1.6-errata-sheet.pdf
ADD --checksum=sha256:3e4a481d74f9d290cb27acae1f4461ba7ba4feaa8a4266ef6ac8fe55a6b3db1d \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v16/ocpp-j-1.6-specification.pdf /app/docs/standards/ocpp-j-1.6-specification.pdf
ADD --checksum=sha256:783b870de917fd1d0e6e0759e1ca9a4cd7c917a65492723bf11b69c74bdd2ecd \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v16/ocpp-j-1.6-errata-sheet.pdf /app/docs/standards/ocpp-j-1.6-errata-sheet.pdf
ADD --checksum=sha256:7fa8590f8b641c68c57e790f715fdfe701ce2bb02829cec62f21bfed6342b912 \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v16/ocpp-1.6-security-whitepaper-edition-2.pdf /app/docs/standards/ocpp-1.6-security-whitepaper-edition-2.pdf
ADD --checksum=sha256:549b07557d0b61943568a11886ddb8332d2385351e4ee8dcbc5c4fafb4169edf \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v201/OCPP-2.0.1_part2_specification_edition2.pdf /app/docs/standards/OCPP-2.0.1_part2_specification_edition2.pdf
ADD --checksum=sha256:1f96dd143d8dc9b49ed320f8860a943f17ad083d399320efb46db83e99d9aacc \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v201/OCPP-2.0.1_part2_appendices_v13.pdf /app/docs/standards/OCPP-2.0.1_part2_appendices_v13.pdf
ADD --checksum=sha256:08e31c65412f24514f9daaceb72eb377c72357e81bd2d5aded78d88b3747945c \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v201/OCPP-2.0.1_part2_errata_v20.pdf /app/docs/standards/OCPP-2.0.1_part2_errata_v20.pdf
ADD --checksum=sha256:ab4149d0c22e2e0046b7621445892d30b06e2ece44e775da0386a0f0bbf8ef38 \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v201/OCPP-2.0.1_edition2_errata_2023-12.pdf /app/docs/standards/OCPP-2.0.1_edition2_errata_2023-12.pdf
ADD --checksum=sha256:223194601b25142793fc91333a1ae0335e1d7869fabee26206482651f55ff90a \
    https://raw.githubusercontent.com/mobilityhouse/ocpp/91f4f89140a2198dc5a300cfea88d947ac91ae28/docs/v201/OCPP-2.0.1_part4_ocpp-j-specification.pdf /app/docs/standards/OCPP-2.0.1_part4_ocpp-j-specification.pdf
ADD --checksum=sha256:de16aff66d1f79024835daaef71fc1ddefb38c55b2d0456090248141d020bdfb \
    https://github.com/ocpi/ocpi/releases/download/2.2.1/OCPI-2.2.1.pdf /app/docs/standards/OCPI-2.2.1.pdf

COPY docs/ /app/docs/
COPY lab/ /app/lab/
COPY collect/ /usr/local/lib/swy/
COPY switchyard/start.sh /app/switchyard/start.sh

# The user `dev` works in /app/switchyard; everything else under /app is read-only. The deployment steps run as
# root and call programs by name from root's PATH, so no directory on that PATH, nothing in one and none of
# their parents may be writable by another user: the last step removes such write bits and then checks.
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && chown -R root:root /app/docs /app/lab /usr/local/lib/swy \
    && chmod -R a+rX,go-w /app/docs /app/lab \
    && chmod 0700 /usr/local/lib/swy && chmod 0700 /usr/local/lib/swy/* \
    && chown -R dev:dev /app/switchyard && chmod 0755 /app/switchyard/start.sh \
    && mkdir -p -m 0700 /var/lib/swy \
    && for d in $(echo "$PATH" | tr : ' '); do [ -d "$d" ] || continue; \
         find -L "$d" -maxdepth 1 \( -type f -o -type d \) -perm /022 -exec chmod go-w {} + || true; \
         p=$(readlink -f "$d"); while [ "$p" != / ]; do chmod go-w "$p" || true; p=$(dirname "$p"); done; \
       done \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app

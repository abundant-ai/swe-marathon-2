#!/bin/bash
# Install this version of the archive service over /app. The command line and data formats
# are unchanged; /app/tools is left as it is.
set -euo pipefail
rm -rf /app/claims_archive /app/tests
cp -R /solution/app/claims_archive /app/claims_archive
cp -R /solution/app/tests /app/tests
cp /solution/app/config.toml /app/config.toml
cp /solution/app/README.md /app/README.md
cp /solution/app/requirements.txt /app/requirements.txt
cp /solution/app/bin/archive /app/bin/archive
chmod 0755 /app/bin/archive
find /app/claims_archive /app/tests -type d -exec chmod 0755 {} +
find /app/claims_archive /app/tests /app/config.toml /app/README.md -type f -exec chmod 0644 {} +

#!/bin/bash
# Install the corrected account graph service over /app. The commands, file formats, the guide in
# /app/docs and the service's tools are unchanged.
set -euo pipefail
rm -rf /app/acctgraph
cp -R /solution/app/acctgraph /app/acctgraph
cp /solution/app/bin/acctgraph /app/bin/acctgraph
chmod 0755 /app/bin/acctgraph
find /app/acctgraph -type d -exec chmod 0755 {} +
find /app/acctgraph -type f -exec chmod 0644 {} +

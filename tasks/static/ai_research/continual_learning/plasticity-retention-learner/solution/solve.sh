#!/bin/bash
# Installs the reference learner and its development record.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
rm -rf /app/plasticity_retention_learner
mkdir -p /app/experiments
cp -r "$here/plasticity_retention_learner" /app/plasticity_retention_learner
cp -r "$here/experiments/." /app/experiments/

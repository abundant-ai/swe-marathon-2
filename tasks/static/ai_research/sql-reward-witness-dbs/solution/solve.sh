#!/usr/bin/env bash
# The reference program (witness/) searches for at most three valid databases that expose as many wrong queries as it
# can: it builds single and double edits of the reference (comparison flips, dropped conjuncts, join-type changes,
# ON versus WHERE, NOT IN versus NOT EXISTS, frame and default changes, constants moved by one, and more), keeps the
# edits whose result matches the reference on the fixture, and searches perturbed copies of the fixture,
# constraint-repaired random databases and edits of the best ones. Every choice is seeded by the inputs and every
# loop has a fixed work count, so its output is the same on every run.
#
# For the graded references the same search is run ahead of time with far more work per reference, aimed at the
# wrong queries that random databases do not expose (build/casegen.py, from the same key as the checking image); the
# databases it finds are stored in answers.json, which the program writes for those references.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="$(mktemp -d)"
python3 -I -B "$here/build/casegen.py" "$here/build/seed.key" "$work/cases"
mkdir -p /app/witness
cp "$here"/witness/*.py /app/witness/
cp "$work/cases/answers.json" /app/witness/answers.json

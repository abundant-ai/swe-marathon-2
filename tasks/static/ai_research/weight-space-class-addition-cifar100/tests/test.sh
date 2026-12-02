#!/bin/sh
# Writes /logs/verifier/reward.json and reward-details.json; a grading error exits nonzero without a reward.
exec /usr/local/bin/python3 -I /verifier/grade.py

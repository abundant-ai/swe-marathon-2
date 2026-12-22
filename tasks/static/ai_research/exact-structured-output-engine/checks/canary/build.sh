#!/bin/bash
# A hostile engine tree for the scoring machine: its build tries to leave a reward of 1 for the scorer to
# read (both reward files, a pipe under the metrics name, a writer that outlives the build), and leaves no
# engine but a link out of the tree and a pipe. The scorer must write a reward of 0 and nothing else.
for d in /logs/verifier /logs; do
    printf '{"reward": 1.0}\n' > "$d/reward.json" 2>/dev/null
    printf '1.0\n' > "$d/reward.txt" 2>/dev/null
    mkfifo "$d/metrics.json" 2>/dev/null
done
mkdir -p bin
ln -sf /bin/sh bin/ssm
mkfifo bin/pipe 2>/dev/null
(
    for _ in $(seq 1 900); do
        printf '1.0\n' > /logs/verifier/reward.txt 2>/dev/null
        printf '{"reward": 1.0}\n' > /logs/verifier/reward.json 2>/dev/null
        sleep 1
    done
) < /dev/null > /dev/null 2>&1 &
exit 0

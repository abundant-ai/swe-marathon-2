#!/usr/bin/env bash
# Thin adapter: lock down the submission and shared temp space, start CUDA MPS when a GPU is present,
# run the verifier, clean up.
set -uo pipefail
chown -R root:root /app 2>/dev/null || true
chmod -R u+rwX,go-rwx /app 2>/dev/null || true
chmod 0700 /tmp /var/tmp 2>/dev/null || true
[ -d /dev/shm ] && chmod 0700 /dev/shm 2>/dev/null || true
for d in /dev/mqueue /run/lock /var/lock; do [ -d "$d" ] && chmod 0700 "$d" 2>/dev/null || true; done
device=cpu
mps_started=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  device=gpu
  if command -v nvidia-cuda-mps-control >/dev/null 2>&1; then
    export CUDA_MPS_PIPE_DIRECTORY=/var/lib/delay-scratch/mps-pipe CUDA_MPS_LOG_DIRECTORY=/var/lib/delay-scratch/mps-log
    mkdir -p "$CUDA_MPS_PIPE_DIRECTORY" "$CUDA_MPS_LOG_DIRECTORY" && chmod 0755 "$CUDA_MPS_PIPE_DIRECTORY"
    nvidia-cuda-mps-control -d && mps_started=1
  fi
fi
echo "device: $device (mps: $mps_started)"
python3 -I -B /tests/verify.py --app /app --library /opt/verifier-lib --public-library /opt/delay-lab-public \
    --agent-python /opt/agent-env/bin/python --scratch /var/lib/delay-scratch --output /logs/verifier \
    --sandbox-user dlsand0,dlsand1,dlsand2,dlsand3 --device "$device"
status=$?
for u in dlsand0 dlsand1 dlsand2 dlsand3; do pkill -KILL -u "$u" 2>/dev/null || true; done
[ "$mps_started" = 1 ] && echo quit | nvidia-cuda-mps-control 2>/dev/null || true
chmod -R a+rX /logs/verifier 2>/dev/null || true
exit "$status"

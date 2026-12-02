#!/usr/bin/env bash
# Reference run: a delta fine-tune of Kev-0.8B on code-labelled rule and policy data, no teacher calls.
set -euo pipefail

export PATH="/opt/kev/.venv/bin:$PATH" HF_HOME="${HF_HOME:-/opt/hf}" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK=/scratch/oracle
BASE_REV=dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68
mkdir -p "$WORK" /app/model /app/train
cp "$HERE/gen_data.py" /app/train/gen_data.py

cat > /app/train/run.sh <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PATH="/opt/kev/.venv/bin:\$PATH" HF_HOME="\${HF_HOME:-/opt/hf}" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
cd /opt/kev
python /app/train/gen_data.py --seed 1 --public /opt/task/public-20.jsonl --out $WORK/train.jsonl
python /app/train/gen_data.py --seed 2 --scale 0.1 --out $WORK/dev.jsonl
python -m kev.train --data $WORK/train.jsonl --base Qwen/Qwen3.5-0.8B-Base --base_revision $BASE_REV \\
  --init_from /opt/models/kev-0.8b --epochs 2 --lr 4e-5 --batch 8 --accum 1 --dtype bf16 \\
  --max_state 1024 --device cuda --seed 0 --out $WORK/run
EOF
chmod +x /app/train/run.sh

cd /opt/kev
export PYTHONPATH=/opt/kev
/app/train/run.sh 2>&1 | tee "$WORK/train.log"
cp "$WORK/run/adapter_config.json" "$WORK/run/adapter_model.safetensors" "$WORK/run/head.pt" /app/model/
cp "$WORK/train.log" /app/train/train.log
echo "# Reference run: see /app/train/run.sh (evaluation did not finish)" > /app/REPORT.md
set +e

for model in released trained; do
  run=/app/model; [ "$model" = released ] && run=/opt/models/kev-0.8b
  for data in dev public; do
    file="$WORK/dev.jsonl"; [ "$data" = public ] && file=/opt/task/public-20.jsonl
    python -m kev.benchmark --run "$run" --data "$file" --device cuda --out "$WORK/bench-$model-$data" > /dev/null
  done
done

python - "$WORK" <<'EOF' > "$WORK/REPORT.md" && cp "$WORK/REPORT.md" /app/REPORT.md
import json, sys
work = sys.argv[1]
acc = lambda m, d: json.load(open(f"{work}/bench-{m}-{d}/report.json"))["clean"]["acc"]
print("# Reference run\n")
print("One delta fine-tune of Kev-0.8B with `kev.train --init_from`, 2 epochs at lr 4e-5, on about 17,500 requests whose")
print("labels are computed by code: Kev's contrastive policy families, report deadlines with a grace period, refund")
print("authorization, random rule trees in four wordings, paraphrase minimal pairs with high word overlap, and the 20")
print("public examples. No teacher data. `/app/train/run.sh` repeats it.\n")
print("| Data | Released Kev-0.8B | Fine-tuned |\n| --- | --- | --- |")
for d, name in (("dev", "generated dev (seed 2, about 1,300 requests)"), ("public", "public-20")):
    print(f"| {name} | {acc('released', d):.3f} | {acc('trained', d):.3f} |")
EOF
cat /app/REPORT.md

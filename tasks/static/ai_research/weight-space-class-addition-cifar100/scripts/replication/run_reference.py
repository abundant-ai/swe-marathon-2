"""Run one learner through the protocol and record validation and test accuracy per increment. Author-side.

usage: python run_reference.py LEARNER.py LABEL SEED OUT_JSON [INCREMENTS(comma)]

Without INCREMENTS the twenty increments run in order. With INCREMENTS (used for the from-scratch learner,
whose increments do not depend on each other) each listed increment starts from a dummy previous file.
"""

import json
import sys
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import protocol

learner, label, seed, out_json = sys.argv[1], sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
only = [int(v) for v in sys.argv[5].split(",")] if len(sys.argv) > 5 else None
device = "cuda" if torch.cuda.is_available() else "cpu"
test = np.load("/app/data/cifar100_test.npz")
order = protocol.class_order(seed)
run = Path("/app/work") / f"{label}_s{seed}"
rows = []
for k in only or range(1, protocol.INCREMENTS + 1):
    out = run / f"only_{k}" if only else run
    out.mkdir(parents=True, exist_ok=True)
    if only and k > 1:
        torch.save(protocol.Net().state_dict(), out / f"increment_{k - 1}.pt")
    row = protocol.run_increment(learner, seed, out, k, protocol.EPOCHS, "/app/data/cifar100_train.npz", device)
    classes = order[: protocol.CLASSES_PER_INCREMENT * k]
    net = protocol.Net().to(device)
    net.load_state_dict(torch.load(out / f"increment_{k}.pt", map_location=device, weights_only=True))
    keep = np.isin(test["labels"], classes)
    mask = torch.full((protocol.CLASSES,), -1e9, device=device)
    mask[torch.from_numpy(classes).to(device)] = 0.0
    x = protocol.normalise(test["images"][keep], device)
    y = torch.from_numpy(test["labels"][keep]).to(device).long()
    row["test_accuracy"] = protocol.accuracy(net, x, y, mask)
    state = out / "state" / "continual_backprop.pt"
    if state.exists():
        row["replaced"] = int(torch.load(state, map_location="cpu", weights_only=True)["replaced"])
    rows.append(row)
    print(json.dumps(row), flush=True)
    out_json.write_text(json.dumps({"label": label, "seed": seed, "increments": rows}) + "\n")

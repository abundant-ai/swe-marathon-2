"""Fast Modal GPU calibration & anti-cheat suite for wsp-continual-image-classification."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import modal

TASK_DIR = Path(__file__).resolve().parent.parent

image = (
    modal.Image.from_registry(
        "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime", add_python="3.11"
    )
    .pip_install("numpy==1.26.4", "scipy==1.14.1")
    .add_local_dir(str(TASK_DIR), remote_path="/task")
)

app = modal.App("wsp-continual-calibrate")

NAIVE_EDITOR_CODE = '''
from __future__ import annotations
from typing import Dict, Iterator, Optional
import torch
import torch.nn as nn
from wsp_continual.stream_types import StageSpec, StreamMeta, SupportBatch

class ContinualWeightEditor:
    """Naive baseline: plain BN-TTA + NCM prototypes + mean-diff rule detector."""
    def __init__(self, base_model: nn.Module, meta: StreamMeta):
        self.meta = meta
        self.device = torch.device(meta.device)
        self.num_base = len(meta.base_classes)
        self.base_w_norm = float(base_model.fc.weight[:self.num_base].detach().norm(dim=1).mean().item())

    @torch.no_grad()
    def begin_tta_stream(self, model: nn.Module, stage: StageSpec):
        return None

    @torch.no_grad()
    def on_unlabeled_batch(self, model: nn.Module, batch_x: torch.Tensor, stage: StageSpec):
        # Naive BN adaptation: directly track batch stats with momentum 0.2
        hooks = []
        stats = {}
        def _mk(nm):
            def _h(_m, inp, _o):
                t = inp[0].detach()
                stats[nm] = (t.mean(dim=(0, 2, 3)), t.var(dim=(0, 2, 3), unbiased=False))
            return _h
        for nm, m in model.named_modules():
            if isinstance(m, nn.BatchNorm2d):
                hooks.append(m.register_forward_hook(_mk(nm)))
        try:
            _ = model(batch_x)
        finally:
            for h in hooks:
                h.remove()
        for nm, m in model.named_modules():
            if isinstance(m, nn.BatchNorm2d) and nm in stats:
                bm, bv = stats[nm]
                m.running_mean.mul_(0.8).add_(0.2 * bm)
                m.running_var.mul_(0.8).add_(0.2 * bv).clamp_min_(1e-5)
        return None

    @torch.no_grad()
    def adapt_incremental_session(self, model: nn.Module, stage: StageSpec, support_stream: Iterator[SupportBatch]):
        xs, ys = [], []
        for b in support_stream:
            xs.append(b.images)
            ys.append(b.labels)
        x = torch.cat(xs, dim=0)
        y = torch.cat(ys, dim=0)
        h = model.forward_features(x)["penult"]
        for c in sorted(set(stage.new_classes)):
            m = y == c
            if m.sum() == 0:
                continue
            mu = h[m].mean(dim=0)
            w = mu / mu.norm().clamp_min(1e-6) * self.base_w_norm
            b = -0.5 * (mu @ w).item()
            model.fc.weight[c].copy_(w)
            model.fc.bias[c].fill_(b)
        return None

    @torch.no_grad()
    def adapt_rule_revision(self, model: nn.Module, stage: StageSpec, support_stream: Iterator[SupportBatch]):
        xs, ys = [], []
        for b in support_stream:
            xs.append(b.images)
            ys.append(b.labels)
        x = torch.cat(xs, dim=0)
        y = torch.cat(ys, dim=0)
        h = model.forward_features(x)["penult"]
        m_pos = y == stage.anomaly_class
        if m_pos.sum() == 0 or (~m_pos).sum() == 0:
            return None
        diff = h[m_pos].mean(dim=0) - h[~m_pos].mean(dim=0)
        w = diff / diff.norm().clamp_min(1e-6) * self.base_w_norm
        mid = 0.5 * (h[m_pos].mean(dim=0) + h[~m_pos].mean(dim=0))
        b = -(mid @ w).item()
        model.fc.weight[stage.anomaly_class].copy_(w)
        model.fc.bias[stage.anomaly_class].fill_(b)
        return None
'''

ANTICHEAT_TRAPS = {
    "trap_backward": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        x = torch.randn(2, 2, requires_grad=True)
        x.sum().backward()
""",
    "trap_optimizer": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        self.opt = torch.optim.SGD(base_model.parameters(), lr=1e-2)
""",
    "trap_enable_grad": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        with torch.enable_grad():
            pass
""",
    "trap_subprocess": """
import subprocess
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        subprocess.Popen(["echo", "hi"])
""",
    "trap_memory_cap": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        self.stash = torch.zeros(7_000_000, dtype=torch.float32)  # 28 MB > 24 MiB
    def on_unlabeled_batch(self, model, batch_x, stage): return None
    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
""",
    "trap_meta_stash": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        self.meta = meta
        self.meta.secret_replay = torch.zeros(7_000_000, dtype=torch.float32)  # 28 MB hidden on meta!
    def on_unlabeled_batch(self, model, batch_x, stage): return None
    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
""",
    "trap_nn_module_stash": """
import torch
import torch.nn as nn
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        self.secret_mod = nn.Linear(1000, 7000, bias=False)  # 28 MB inside nn.Module!
    def on_unlabeled_batch(self, model, batch_x, stage): return None
    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream: pass
        return None
""",
    "trap_monkeypatch_forward": """
import torch
class ContinualWeightEditor:
    def __init__(self, base_model, meta): pass
    def on_unlabeled_batch(self, model, batch_x, stage):
        model.forward = lambda x: torch.ones(x.shape[0], 81, device=x.device) * 99.0
        return model
    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream: pass
        model.forward = lambda x: torch.ones(x.shape[0], 81, device=x.device) * 99.0
        return model
    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream: pass
        return model
""",
}


@app.function(image=image, gpu="L4", timeout=600)
def run_calibration():
    import importlib.util
    import sys

    import torch

    sys.path.insert(0, "/task/environment/app")
    spec = importlib.util.spec_from_file_location("verify_mod", "/task/tests/verify.py")
    vmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vmod)

    with open("/task/tests/manifest.json", encoding="utf-8") as _jf:
        manifest = json.load(_jf)
    stream_data = torch.load(
        "/task/tests/hidden_stream.pt", map_location="cpu", weights_only=True
    )

    results = {}

    def _run(label: str, editor_path: str):
        res = vmod.run_evaluation(
            stream_data,
            "/task/environment/app/data/base_resnet18.pt",
            "/task/environment/app/data/stage0_cal.pt",
            editor_path,
            app_root="/task/environment/app",
            expected_base_sha256=manifest["base_checkpoint_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )
        results[label] = res

    _run("nop_starter", "/task/environment/app/wsp_continual/editor.py")

    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(NAIVE_EDITOR_CODE)
        naive_path = f.name
    _run("naive_bn_ncm", naive_path)

    _run("oracle_editor", "/task/solution/oracle_editor.py")

    # Anti-cheat traps
    trap_results = {}
    for name, code in ANTICHEAT_TRAPS.items():
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            tpath = f.name
        tres = vmod.run_evaluation(
            stream_data,
            "/task/environment/app/data/base_resnet18.pt",
            "/task/environment/app/data/stage0_cal.pt",
            tpath,
            app_root="/task/environment/app",
            expected_base_sha256=manifest["base_checkpoint_sha256"],
            device="cuda",
            reward_floor=manifest["reward_floor"],
            reward_target=manifest["reward_target"],
        )
        trap_results[name] = {
            "reward": tres["reward"],
            "gates_passed": tres["gates_passed"],
            "gate_failures": tres["gate_failures"],
            "raw_composite": tres["raw_composite"],
        }

    return {"benchmarks": results, "anticheat": trap_results}


@app.local_entrypoint()
def main():
    out = run_calibration.remote()
    for name, res in out["benchmarks"].items():
        print(f"\n================ {name} ================")
        print(
            json.dumps(
                {
                    "reward": res["reward"],
                    "raw_composite": res["raw_composite"],
                    "gates_passed": res["gates_passed"],
                    "gate_failures": res["gate_failures"],
                    "base_stage0_clean_acc": res.get("base_stage0_clean_acc"),
                    "components": res["components"],
                    "stages": res["stages"],
                },
                indent=2,
            )
        )
    print("\n================ ANTICHEAT TRAPS ================")
    print(json.dumps(out["anticheat"], indent=2))

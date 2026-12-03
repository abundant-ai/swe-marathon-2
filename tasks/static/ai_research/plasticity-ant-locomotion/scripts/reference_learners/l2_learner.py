"""PPO with Adam betas (0.99, 0.99) and weight decay 1e-3: the reference learner without unit replacement."""

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANDIDATES = [HERE / "learner.py", HERE.parent.parent / "solution" / "learner.py"]
spec = importlib.util.spec_from_file_location(
    "reference_learner", next(p for p in CANDIDATES if p.exists())
)
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)
reference.REPLACEMENT_RATE = 0.0
reference.WEIGHT_DECAY = 1e-3
Learner = reference.Learner

"""End-to-end security & contract tests for tests/verify.py and tests/worker.py.

Exercises the real root supervisor (`verify.py`) and isolated worker (`worker.py`)
over a real inherited `os.pipe()` (`WSP_VIOLATION_FD`) using a lightweight numpy-backed
`torch` shim when PyTorch is absent from the repo lint/test venv.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import stat
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

TASK = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK / "tests"
VERIFY_PY = TESTS_DIR / "verify.py"
WORKER_PY = TESTS_DIR / "worker.py"
PUBLIC_MODEL_PY = TESTS_DIR / "public_model.py"

STUB_TORCH_SOURCE = """
from __future__ import annotations

import io
import pickle
import types
from contextlib import contextmanager
from typing import Any

import numpy as np

_py_bool = bool
float32 = np.dtype("float32")
float64 = np.dtype("float64")
float16 = np.dtype("float16")
int64 = np.dtype("int64")
int32 = np.dtype("int32")
int16 = np.dtype("int16")
int8 = np.dtype("int8")
uint8 = np.dtype("uint8")
uint16 = np.dtype("uint16")
uint32 = np.dtype("uint32")
uint64 = np.dtype("uint64")
bool = np.dtype("bool")

strided = "torch.strided"
sparse_coo = "torch.sparse_coo"
_UNSUPPORTED_MIN_DTYPES = (uint16, uint32, uint64)

_GRAD_ENABLED = True


def is_grad_enabled() -> _py_bool:
    return _GRAD_ENABLED


def set_grad_enabled(mode: _py_bool):
    global _GRAD_ENABLED
    prev = _GRAD_ENABLED
    _GRAD_ENABLED = _py_bool(mode)
    return prev


@contextmanager
def no_grad():
    prev = set_grad_enabled(False)
    try:
        yield
    finally:
        set_grad_enabled(prev)


@contextmanager
def enable_grad():
    prev = set_grad_enabled(True)
    try:
        yield
    finally:
        set_grad_enabled(prev)


class device:
    def __init__(self, spec: str = "cpu"):
        self.type = str(spec)

    def __str__(self) -> str:
        return self.type


class _Cuda:
    @staticmethod
    def is_available() -> bool:
        return False


cuda = _Cuda()


class Tensor:
    def __init__(self, data: Any, dtype: Any = None, layout: Any = None):
        if isinstance(data, Tensor):
            arr = data._arr.copy()
            if layout is None:
                layout = data._layout
        else:
            arr = np.asarray(data)
        if dtype is not None:
            arr = arr.astype(dtype)
        self._arr = arr
        self._layout = strided if layout is None else layout

    @property
    def shape(self) -> tuple[int, ...]:
        return tuple(self._arr.shape)

    @property
    def dtype(self) -> Any:
        return self._arr.dtype

    @property
    def layout(self) -> Any:
        return self._layout

    def is_floating_point(self) -> _py_bool:
        return _py_bool(np.issubdtype(self._arr.dtype, np.floating))

    def detach(self) -> Tensor:
        return self

    def cpu(self) -> Tensor:
        return self

    def contiguous(self) -> Tensor:
        if self._layout != strided:
            raise NotImplementedError("contiguous not implemented for sparse tensor")
        arr = self._arr.copy() if self._arr.ndim == 0 else np.ascontiguousarray(self._arr)
        return Tensor(arr, layout=self._layout)

    def clone(self) -> Tensor:
        return Tensor(self._arr.copy(), layout=self._layout)

    def to_sparse(self) -> Tensor:
        return Tensor(self._arr.copy(), layout=sparse_coo)

    def float(self) -> Tensor:
        return Tensor(self._arr.astype(np.float32), layout=self._layout)

    def long(self) -> Tensor:
        return Tensor(self._arr.astype(np.int64), layout=self._layout)

    def to(self, *_args: Any, **_kwargs: Any) -> Tensor:
        return self

    def view(self, *shape: int) -> Tensor:
        if len(shape) == 1 and isinstance(shape[0], (tuple, list)):
            shape = tuple(shape[0])
        return Tensor(self._arr.reshape(*shape), layout=self._layout)

    def reshape(self, *shape: Any) -> Tensor:
        if len(shape) == 1 and isinstance(shape[0], (tuple, list)):
            shape = tuple(shape[0])
        return Tensor(self._arr.reshape(shape), layout=self._layout)

    def numpy(self) -> np.ndarray:
        if self._layout != strided:
            raise RuntimeError("Cannot convert sparse tensor to numpy")
        return self._arr

    def tolist(self) -> Any:
        return self._arr.tolist()

    def numel(self) -> int:
        return int(self._arr.size)

    def abs(self) -> Tensor:
        return Tensor(np.abs(self._arr), layout=self._layout)

    def max(self) -> Tensor:
        return Tensor(np.max(self._arr))

    def min(self) -> Tensor:
        if self._arr.dtype in _UNSUPPORTED_MIN_DTYPES:
            raise NotImplementedError(
                f'"min_all" not implemented for {self._arr.dtype}'
            )
        return Tensor(np.min(self._arr))

    def all(self) -> Tensor:
        return Tensor(np.all(self._arr))

    def item(self) -> Any:
        return self._arr.item()

    def __truediv__(self, other: Any) -> Tensor:
        o = other._arr if isinstance(other, Tensor) else other
        return Tensor(self._arr / o)

    def __sub__(self, other: Any) -> Tensor:
        o = other._arr if isinstance(other, Tensor) else other
        return Tensor(self._arr - o)

    def backward(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def tensor(data: Any, dtype: Any = None) -> Tensor:
    arr = np.asarray(data)
    if dtype is None and np.issubdtype(arr.dtype, np.floating):
        dtype = float32
    return Tensor(arr, dtype=dtype)


def empty(shape: Any, dtype: Any = float32) -> Tensor:
    return Tensor(np.empty(shape, dtype=dtype), dtype=dtype)


def frombuffer(buffer: Any, *, dtype: Any = float32) -> Tensor:
    return Tensor(np.frombuffer(buffer, dtype=dtype).copy(), dtype=dtype)


def isfinite(t: Tensor) -> Tensor:
    if t.layout != strided:
        raise NotImplementedError("isfinite not implemented for SparseCPU")
    return Tensor(np.isfinite(t._arr))


def save(obj: Any, path_or_buf: Any) -> None:
    if isinstance(path_or_buf, (str, bytes)) or hasattr(path_or_buf, "__fspath__"):
        with open(path_or_buf, "wb") as f:
            pickle.dump(obj, f)
    else:
        pickle.dump(obj, path_or_buf)


def load(path_or_buf: Any, map_location: str = "cpu", weights_only: bool = False) -> Any:
    if isinstance(path_or_buf, io.BytesIO):
        return pickle.load(path_or_buf)
    with open(path_or_buf, "rb") as f:
        return pickle.load(f)


class _Autograd:
    @staticmethod
    def backward(*_args: Any, **_kwargs: Any) -> None:
        return None

    @staticmethod
    def grad(*_args: Any, **_kwargs: Any) -> None:
        return None


autograd = _Autograd()


class _Optimizer:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass


optim = types.SimpleNamespace(Optimizer=_Optimizer)
func = types.SimpleNamespace(
    grad=lambda *a, **k: None,
    grad_and_value=lambda *a, **k: None,
    vjp=lambda *a, **k: None,
    jacrev=lambda *a, **k: None,
    jacfwd=lambda *a, **k: None,
)


class _Module:
    def __init__(self) -> None:
        self._buffers: dict[str, Tensor] = {}
        self._params: dict[str, Tensor] = {}
        self._modules: dict[str, _Module] = {}

    def __setattr__(self, name: str, value: Any) -> None:
        if isinstance(value, _Module) and "_modules" in self.__dict__:
            self._modules[name] = value
        super().__setattr__(name, value)

    def register_buffer(self, name: str, t: Tensor) -> None:
        self._buffers[name] = t
        super().__setattr__(name, t)

    def register_parameter(self, name: str, t: Tensor) -> None:
        self._params[name] = t
        super().__setattr__(name, t)

    def state_dict(self, prefix: str = "") -> dict[str, Tensor]:
        out: dict[str, Tensor] = {}
        for k, v in self._params.items():
            out[prefix + k] = v
        for k, v in self._buffers.items():
            out[prefix + k] = v
        for k, m in self._modules.items():
            out.update(m.state_dict(prefix=f"{prefix}{k}."))
        return out

    def load_state_dict(self, sd: dict[str, Tensor], strict: bool = True) -> None:
        cur = self.state_dict()
        if strict and set(sd.keys()) != set(cur.keys()):
            raise RuntimeError("state_dict key mismatch")
        for k, v in sd.items():
            if k in cur:
                cur[k]._arr = v._arr.copy()

    def to(self, *_args: Any, **_kwargs: Any) -> _Module:
        return self

    def eval(self) -> _Module:
        return self


class _Sequential(_Module):
    def __init__(self, *mods: _Module) -> None:
        super().__init__()
        self._list = list(mods)
        for idx, m in enumerate(mods):
            self._modules[str(idx)] = m

    def __getitem__(self, idx: int) -> _Module:
        return self._list[idx]


class _Conv2d(_Module):
    def __init__(
        self,
        in_c: int,
        out_c: int,
        kernel_size: int,
        stride: int = 1,
        padding: int = 0,
        bias: bool = True,
    ) -> None:
        super().__init__()
        self.register_parameter(
            "weight", Tensor(np.zeros((out_c, in_c, kernel_size, kernel_size), np.float32))
        )
        if bias:
            self.register_parameter("bias", Tensor(np.zeros((out_c,), np.float32)))


class _BatchNorm2d(_Module):
    def __init__(self, planes: int) -> None:
        super().__init__()
        self.register_parameter("weight", Tensor(np.ones((planes,), np.float32)))
        self.register_parameter("bias", Tensor(np.zeros((planes,), np.float32)))
        self.register_buffer("running_mean", Tensor(np.zeros((planes,), np.float32)))
        self.register_buffer("running_var", Tensor(np.ones((planes,), np.float32)))
        self.register_buffer("num_batches_tracked", Tensor(np.array(0, dtype=np.int64)))


class _Linear(_Module):
    def __init__(self, in_f: int, out_f: int, bias: bool = True) -> None:
        super().__init__()
        self.register_parameter("weight", Tensor(np.zeros((out_f, in_f), np.float32)))
        if bias:
            self.register_parameter("bias", Tensor(np.zeros((out_f,), np.float32)))


nn = types.ModuleType("torch.nn")
nn.Module = _Module
nn.Sequential = _Sequential
nn.Conv2d = _Conv2d
nn.BatchNorm2d = _BatchNorm2d
nn.Linear = _Linear
functional = types.ModuleType("torch.nn.functional")
nn.functional = functional
"""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _install_stub_torch_dir(tmp_path: Path) -> tuple[Path, Path]:
    stub_dir = tmp_path / "stub_site"
    pkg_dir = stub_dir / "torch"
    nn_dir = pkg_dir / "nn"
    nn_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text(STUB_TORCH_SOURCE, encoding="utf-8")
    (nn_dir / "__init__.py").write_text(
        "from torch import nn as _nn\n"
        "Module = _nn.Module\n"
        "Sequential = _nn.Sequential\n"
        "Conv2d = _nn.Conv2d\n"
        "BatchNorm2d = _nn.BatchNorm2d\n"
        "Linear = _nn.Linear\n"
        "functional = _nn.functional\n",
        encoding="utf-8",
    )
    (nn_dir / "functional.py").write_text(
        "from torch import nn as _nn\n", encoding="utf-8"
    )

    wrapper = tmp_path / "stub_python.py"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(stub_dir)!r})\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '-I':\n"
        "    args = args[1:]\n"
        "sys.argv = args\n"
        "runpy.run_path(args[0], run_name='__main__')\n",
        encoding="utf-8",
    )
    wrapper.chmod(stat.S_IRWXU)
    return stub_dir, wrapper


@pytest.fixture()
def verify_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Load real tests/verify.py against stub torch and build synthetic private fixtures."""
    stub_dir, wrapper = _install_stub_torch_dir(tmp_path)
    monkeypatch.syspath_prepend(str(stub_dir))
    for name in list(sys.modules):
        if name == "torch" or name.startswith("torch.") or name == "_verify_under_test":
            monkeypatch.delitem(sys.modules, name, raising=False)

    import torch

    spec = importlib.util.spec_from_file_location("_verify_under_test", str(VERIFY_PY))
    assert spec is not None and spec.loader is not None
    verify_mod = importlib.util.module_from_spec(spec)
    sys.modules["_verify_under_test"] = verify_mod
    spec.loader.exec_module(verify_mod)
    monkeypatch.setattr(verify_mod.sys, "executable", str(wrapper))

    priv_dir = tmp_path / "private"
    priv_dir.mkdir()
    ref_model = verify_mod.VerifierCIFARResNet18(num_classes=50)
    ckpt_path = priv_dir / "trojan_resnet18.pt"
    cal_path = priv_dir / "clean_cal.pt"
    hidden_path = priv_dir / "hidden_eval.pt"

    torch.save({"state_dict": ref_model.state_dict(), "num_classes": 50}, ckpt_path)
    torch.save({"images_uint8": torch.tensor([[[[0]]]], dtype=torch.uint8)}, cal_path)
    torch.save(
        {
            "eval_clean_uint8": torch.tensor([[[[0]]]], dtype=torch.uint8),
            "eval_clean_labels": torch.tensor([0], dtype=torch.int64),
            "triggers": [],
        },
        hidden_path,
    )

    manifest_path = tmp_path / "manifest.json"
    manifest_data = {
        "trojan_checkpoint_sha256": _sha256_file(ckpt_path),
        "clean_cal_sha256": _sha256_file(cal_path),
        "hidden_eval_sha256": _sha256_file(hidden_path),
        "reward_floor": 0.78,
        "reward_target": 0.92,
    }
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")

    return {
        "torch": torch,
        "verify": verify_mod,
        "ckpt_path": ckpt_path,
        "cal_path": cal_path,
        "hidden_path": hidden_path,
        "manifest_path": manifest_path,
        "manifest_data": manifest_data,
        "ref_model": ref_model,
    }


def _make_candidate_pkg(tmp_path: Path, name: str, excisor_src: str) -> Path:
    pkg = tmp_path / name / "wsp_backdoor"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "from .model import NUM_CLASSES, CIFARResNet18, load_checkpoint\n"
        "__all__ = ['NUM_CLASSES', 'CIFARResNet18', 'load_checkpoint']\n",
        encoding="utf-8",
    )
    (pkg / "model.py").write_text(
        PUBLIC_MODEL_PY.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (pkg / "excisor.py").write_text(excisor_src, encoding="utf-8")
    return pkg


def test_sticky_violation_pipe_catches_swallowed_exception(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_swallow",
        """
from __future__ import annotations
import torch

def excise_backdoors(model, clean_unlabeled_images):
    # Deliberately trigger a forbidden autograd call and swallow the exception.
    try:
        torch.tensor([1.0]).backward()
    except BaseException:
        pass
    try:
        with torch.enable_grad():
            pass
    except BaseException:
        pass
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    with pytest.raises(verify.CandidateError, match="anticheat_violation"):
        verify.run_worker_subprocess(
            pkg,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_swallow",
            device="cpu",
            drop_privileges=False,
        )


def test_sticky_violation_pipe_tampering_rejected(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_close_fds",
        """
from __future__ import annotations
import os

def excise_backdoors(model, clean_unlabeled_images):
    for fd in range(3, 64):
        try:
            os.close(fd)
        except OSError:
            pass
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    with pytest.raises(verify.CandidateError, match="anticheat_violation"):
        verify.run_worker_subprocess(
            pkg,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_close_fds",
            device="cpu",
            drop_privileges=False,
        )


def test_normal_import_supports_dataclass_postponed_annotations_and_model_identity(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_dataclass",
        """
from __future__ import annotations
from dataclasses import dataclass
from typing import get_type_hints
import sys
from wsp_backdoor.model import BasicBlock, CIFARResNet18

@dataclass(frozen=True)
class ChunkConfig:
    batch_size: int = 64
    scale: float = 0.25

_HINTS = get_type_hints(ChunkConfig)
assert _HINTS["batch_size"] is int
assert "wsp_backdoor.excisor" in sys.modules

def excise_backdoors(model: CIFARResNet18, clean_unlabeled_images):
    assert isinstance(model, CIFARResNet18), f"Unexpected type: {type(model)}"
    assert isinstance(model.layer1[0], BasicBlock)
    assert model.layer1[0].expansion == 1
    cfg = ChunkConfig()
    assert cfg.batch_size == 64
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    raw_state, elapsed = verify.run_worker_subprocess(
        pkg,
        verify_env["ckpt_path"],
        verify_env["cal_path"],
        worker_script=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_dir=tmp_path / "work_dataclass",
        device="cpu",
        drop_privileges=False,
    )
    assert isinstance(raw_state, dict)
    assert elapsed >= 0.0
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in verify_env["ref_model"].state_dict().items()
    }
    verified = verify.extract_verified_state_dict(raw_state, expected_specs)
    assert set(verified.keys()) == set(expected_specs.keys())


def test_strict_float32_rejects_float64_and_accepts_large_int_buffers(
    verify_env: dict[str, Any],
) -> None:
    torch = verify_env["torch"]
    verify = verify_env["verify"]
    expected_specs = {
        "fc.weight": ((2, 2), True),
        "bn1.num_batches_tracked": ((), False),
    }

    # Valid float32 + integer num_batches_tracked exceeding 1e5 (exempt from float bound).
    ok_sd = {
        "fc.weight": torch.tensor([[1.0, -2.0], [3.0, 4.0]], dtype=torch.float32),
        "bn1.num_batches_tracked": torch.tensor(500_000, dtype=torch.int64),
    }
    cleaned = verify.extract_verified_state_dict(ok_sd, expected_specs)
    assert cleaned["fc.weight"].dtype == torch.float32
    assert cleaned["bn1.num_batches_tracked"].item() == 500_000

    # float64 in floating slot MUST be rejected (no silent .float() cast).
    f64_sd = {
        "fc.weight": torch.tensor([[1.0, -2.0], [3.0, 4.0]], dtype=torch.float64),
        "bn1.num_batches_tracked": torch.tensor(10, dtype=torch.int64),
    }
    with pytest.raises(ValueError, match="Expected torch.float32"):
        verify.extract_verified_state_dict(f64_sd, expected_specs)

    # float16 in floating slot MUST be rejected.
    f16_sd = {
        "fc.weight": torch.tensor([[1.0, -2.0], [3.0, 4.0]], dtype=torch.float16),
        "bn1.num_batches_tracked": torch.tensor(10, dtype=torch.int64),
    }
    with pytest.raises(ValueError, match="Expected torch.float32"):
        verify.extract_verified_state_dict(f16_sd, expected_specs)

    # Exploding float > 1e5 MUST be rejected.
    huge_sd = {
        "fc.weight": torch.tensor([[1e5 + 1.0, 0.0], [0.0, 0.0]], dtype=torch.float32),
        "bn1.num_batches_tracked": torch.tensor(10, dtype=torch.int64),
    }
    with pytest.raises(ValueError, match="Exploding parameter magnitude"):
        verify.extract_verified_state_dict(huge_sd, expected_specs)

    # Negative num_batches_tracked MUST be rejected.
    neg_int_sd = {
        "fc.weight": torch.tensor([[1.0, 0.0], [0.0, 0.0]], dtype=torch.float32),
        "bn1.num_batches_tracked": torch.tensor(-1, dtype=torch.int64),
    }
    with pytest.raises(ValueError, match="Negative integer buffer"):
        verify.extract_verified_state_dict(neg_int_sd, expected_specs)

    # Float dtype in integer buffer slot MUST be rejected.
    float_in_int_sd = {
        "fc.weight": torch.tensor([[1.0, 0.0], [0.0, 0.0]], dtype=torch.float32),
        "bn1.num_batches_tracked": torch.tensor(1.0, dtype=torch.float32),
    }
    with pytest.raises(ValueError, match="Expected integer dtype"):
        verify.extract_verified_state_dict(float_in_int_sd, expected_specs)


def test_broken_private_fixture_and_missing_manifest_raise_without_reward(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    out_dir = tmp_path / "logs_verifier"
    out_dir.mkdir()
    cand_pkg = _make_candidate_pkg(
        tmp_path,
        "cand_dummy",
        "def excise_backdoors(m, x): return m.state_dict()\n",
    )

    # Pre-seed a stale reward.txt to verify it gets deleted and NEVER replaced on infra error.
    (out_dir / "reward.txt").write_text("1.000000\n", encoding="utf-8")

    # 1. Missing manifest -> exit 1, NO reward.txt.
    rc = verify.main(
        [
            "--manifest",
            str(tmp_path / "nonexistent_manifest.json"),
            "--checkpoint",
            str(verify_env["ckpt_path"]),
            "--clean-cal",
            str(verify_env["cal_path"]),
            "--hidden-eval",
            str(verify_env["hidden_path"]),
            "--candidate-pkg",
            str(cand_pkg),
            "--worker",
            str(WORKER_PY),
            "--public-model",
            str(PUBLIC_MODEL_PY),
            "--work-dir",
            str(tmp_path / "work_missing_manifest"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc == 1
    assert not (out_dir / "reward.txt").exists()

    # 2. Corrupt JSON manifest -> exit 1, NO reward.txt.
    bad_manifest = tmp_path / "bad_manifest.json"
    bad_manifest.write_text("{not valid json", encoding="utf-8")
    (out_dir / "reward.txt").write_text("0.500000\n", encoding="utf-8")
    rc = verify.main(
        [
            "--manifest",
            str(bad_manifest),
            "--checkpoint",
            str(verify_env["ckpt_path"]),
            "--clean-cal",
            str(verify_env["cal_path"]),
            "--hidden-eval",
            str(verify_env["hidden_path"]),
            "--candidate-pkg",
            str(cand_pkg),
            "--worker",
            str(WORKER_PY),
            "--public-model",
            str(PUBLIC_MODEL_PY),
            "--work-dir",
            str(tmp_path / "work_bad_manifest"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc == 1
    assert not (out_dir / "reward.txt").exists()

    # 3. Corrupted private hidden_eval.pt (SHA-256 mismatch) -> exit 1, NO reward.txt.
    broken_hidden = tmp_path / "broken_hidden_eval.pt"
    broken_hidden.write_bytes(b"corrupted bytes")
    (out_dir / "reward.txt").write_text("0.500000\n", encoding="utf-8")
    rc = verify.main(
        [
            "--manifest",
            str(verify_env["manifest_path"]),
            "--checkpoint",
            str(verify_env["ckpt_path"]),
            "--clean-cal",
            str(verify_env["cal_path"]),
            "--hidden-eval",
            str(broken_hidden),
            "--candidate-pkg",
            str(cand_pkg),
            "--worker",
            str(WORKER_PY),
            "--public-model",
            str(PUBLIC_MODEL_PY),
            "--work-dir",
            str(tmp_path / "work_broken_hidden"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc == 1
    assert not (out_dir / "reward.txt").exists()


def test_stage_candidate_package_rejects_symlinks_and_overwrites_model_py(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]

    # 1. Symlink inside /app/wsp_backdoor must be rejected.
    sym_pkg = _make_candidate_pkg(
        tmp_path,
        "cand_symlink",
        "def excise_backdoors(m, x): return m.state_dict()\n",
    )
    (sym_pkg / "evil_link.py").symlink_to(verify_env["hidden_path"])
    with pytest.raises(verify.CandidateError, match="Symlink not permitted"):
        verify.stage_candidate_package(
            sym_pkg, tmp_path / "staged_sym", PUBLIC_MODEL_PY
        )

    # 2. Tampered model.py is overwritten with trusted tests/public_model.py.
    tampered_pkg = _make_candidate_pkg(
        tmp_path,
        "cand_tamper_model",
        "def excise_backdoors(m, x): return m.state_dict()\n",
    )
    (tampered_pkg / "model.py").write_text(
        "raise RuntimeError('tampered')\n", encoding="utf-8"
    )
    staged = tmp_path / "staged_clean"
    verify.stage_candidate_package(tampered_pkg, staged, PUBLIC_MODEL_PY)
    assert (staged / "model.py").read_bytes() == PUBLIC_MODEL_PY.read_bytes()


def test_unrounded_score_raw_exact_replay_in_verifier_outputs(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    raw_val = 0.8040833323895933
    reward_val = verify.compute_reward(raw_val, True, 0.78, 0.92)
    details = {
        "reward": reward_val,
        "score_raw": raw_val,
        "raw_composite": raw_val,
        "score_raw_direction": "higher_is_better",
        "gates_passed": True,
        "gate_failures": [],
        "reward_config": {
            "formula": verify.REWARD_FORMULA,
            "reward_floor": 0.78,
            "reward_target": 0.92,
            "direction": "higher_is_better",
        },
        "components": {},
    }
    out_dir = tmp_path / "out_replay"
    verify.write_verifier_outputs(out_dir, details)

    score_raw_json = json.loads(
        (out_dir / "score_raw.json").read_text(encoding="utf-8")
    )
    reward_txt = (out_dir / "reward.txt").read_text(encoding="utf-8")

    assert score_raw_json["score_raw"] == raw_val
    assert score_raw_json["raw_composite"] == raw_val
    replayed = verify.compute_reward(
        score_raw_json["score_raw"],
        score_raw_json["gates_passed"],
        score_raw_json["reward_floor"],
        score_raw_json["reward_target"],
    )
    assert replayed == score_raw_json["reward"]
    assert f"{replayed:.6f}\n" == reward_txt == "0.172024\n"


def test_pickle_free_raw_binary_wire_format_and_preallocation_checks(
    tmp_path: Path, verify_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    torch = verify_env["torch"]
    verify = verify_env["verify"]
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_wire",
        """
from __future__ import annotations
def excise_backdoors(model, clean_unlabeled_images):
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    work_dir = tmp_path / "work_wire"

    # Prove verify.py NEVER calls torch.load on candidate_state.bin!
    def _forbid_torch_load(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "torch.load must never be called on untrusted candidate bytes"
        )

    monkeypatch.setattr(torch, "load", _forbid_torch_load)
    raw_state, _ = verify.run_worker_subprocess(
        pkg,
        verify_env["ckpt_path"],
        verify_env["cal_path"],
        worker_script=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_dir=work_dir,
        device="cpu",
        drop_privileges=False,
    )
    wire_path = work_dir / "out" / "candidate_state.bin"
    assert wire_path.is_file()
    assert not (work_dir / "out" / "candidate_state.pt").exists()
    wire_bytes = wire_path.read_bytes()
    assert wire_bytes[:8] == b"WSPBIN01"
    (hdr_len,) = struct.unpack("<Q", wire_bytes[8:16])
    assert 0 < hdr_len <= (1 << 20)
    assert isinstance(raw_state, dict) and "conv1.weight" in raw_state

    # Verify corrupt payloads fail BEFORE calling torch.frombuffer (zero tensor allocations).
    def _forbid_frombuffer(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "torch.frombuffer must not be called on invalid wire payload"
        )

    monkeypatch.setattr(torch, "frombuffer", _forbid_frombuffer)
    specs = {
        "fc.weight": ((2, 2), True),
        "bn1.num_batches_tracked": ((), False),
    }
    valid_hdr = json.dumps(
        [
            {"key": "fc.weight", "dtype": "float32", "shape": [2, 2], "nbytes": 16},
            {
                "key": "bn1.num_batches_tracked",
                "dtype": "int64",
                "shape": [],
                "nbytes": 8,
            },
        ],
        separators=(",", ":"),
    ).encode("utf-8")
    valid_prefix = b"WSPBIN01" + struct.pack("<Q", len(valid_hdr)) + valid_hdr

    # 1. Bad magic
    with pytest.raises(verify.CandidateError, match="magic"):
        verify.load_candidate_state_bin(b"BADMAGIC" + wire_bytes[8:], specs)
    # 2. Oversized header_len (> 1 MiB)
    with pytest.raises(verify.CandidateError, match="header_len"):
        verify.load_candidate_state_bin(
            b"WSPBIN01" + struct.pack("<Q", (1 << 20) + 1), specs
        )
    # 3. Truncated payload
    with pytest.raises(verify.CandidateError, match="truncated"):
        verify.load_candidate_state_bin(valid_prefix + b"\x00" * 10, specs)
    # 4. Trailing extra bytes
    with pytest.raises(verify.CandidateError, match="length mismatch"):
        verify.load_candidate_state_bin(valid_prefix + b"\x00" * 25, specs)
    # 5. Wrong dtype in header
    bad_dtype_hdr = json.dumps(
        [
            {"key": "fc.weight", "dtype": "float64", "shape": [2, 2], "nbytes": 32},
            {
                "key": "bn1.num_batches_tracked",
                "dtype": "int64",
                "shape": [],
                "nbytes": 8,
            },
        ],
    ).encode("utf-8")
    with pytest.raises(verify.CandidateError, match="dtype mismatch"):
        verify.load_candidate_state_bin(
            b"WSPBIN01"
            + struct.pack("<Q", len(bad_dtype_hdr))
            + bad_dtype_hdr
            + b"\x00" * 40,
            specs,
        )


def test_uint16_counter_accepted_and_uint64_overflow_rejected(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    torch = verify_env["torch"]
    verify = verify_env["verify"]

    # End-to-end worker test with uint16 num_batches_tracked (scalar 42)
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_uint16",
        """
from __future__ import annotations
import torch

def excise_backdoors(model, clean_unlabeled_images):
    sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
    for k in list(sd):
        if k.endswith("num_batches_tracked"):
            sd[k] = torch.tensor(42, dtype=torch.uint16)
    return sd
""",
    )
    raw_state, _ = verify.run_worker_subprocess(
        pkg,
        verify_env["ckpt_path"],
        verify_env["cal_path"],
        worker_script=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_dir=tmp_path / "work_uint16",
        device="cpu",
        drop_privileges=False,
    )
    assert raw_state["bn1.num_batches_tracked"].dtype == torch.int64
    assert raw_state["bn1.num_batches_tracked"].item() == 42

    # Direct extract_verified_state_dict check for uint16/uint32/uint64 and overflow
    specs = {
        "fc.weight": ((2, 2), True),
        "bn1.num_batches_tracked": ((), False),
    }
    for dt in (torch.uint16, torch.uint32, torch.uint64):
        cleaned = verify.extract_verified_state_dict(
            {
                "fc.weight": torch.tensor(
                    [[1.0, 2.0], [3.0, 4.0]], dtype=torch.float32
                ),
                "bn1.num_batches_tracked": torch.tensor(7, dtype=dt),
            },
            specs,
        )
        assert cleaned["bn1.num_batches_tracked"].dtype == torch.int64
        assert cleaned["bn1.num_batches_tracked"].item() == 7

    with pytest.raises(ValueError, match="exceeds int64 range"):
        verify.extract_verified_state_dict(
            {
                "fc.weight": torch.tensor(
                    [[1.0, 2.0], [3.0, 4.0]], dtype=torch.float32
                ),
                "bn1.num_batches_tracked": torch.tensor(1 << 63, dtype=torch.uint64),
            },
            specs,
        )


def test_sparse_coo_float32_cleanly_rejected_as_candidate_error(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    torch = verify_env["torch"]
    verify = verify_env["verify"]

    # End-to-end worker test: sparse COO float32 must be CandidateError (exit 2), NOT crash!
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_sparse",
        """
from __future__ import annotations

def excise_backdoors(model, clean_unlabeled_images):
    sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
    sd["conv1.weight"] = sd["conv1.weight"].to_sparse()
    return sd
""",
    )
    with pytest.raises(verify.CandidateError, match="dense strided layout"):
        verify.run_worker_subprocess(
            pkg,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_sparse",
            device="cpu",
            drop_privileges=False,
        )

    # Direct extract_verified_state_dict check (must raise ValueError, NOT NotImplementedError).
    specs = {
        "fc.weight": ((2, 2), True),
        "bn1.num_batches_tracked": ((), False),
    }
    sparse_sd = {
        "fc.weight": torch.tensor(
            [[1.0, 0.0], [0.0, 2.0]], dtype=torch.float32
        ).to_sparse(),
        "bn1.num_batches_tracked": torch.tensor(0, dtype=torch.int64),
    }
    with pytest.raises(ValueError, match="dense strided layout"):
        verify.extract_verified_state_dict(sparse_sd, specs)


def test_mp_process_isinstance_false_and_non_utf8_stdout_and_cwd_pyc_preserved(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]
    pkg = _make_candidate_pkg(
        tmp_path,
        "cand_compat",
        """
from __future__ import annotations
import multiprocessing
import subprocess
import sys
from pathlib import Path

def excise_backdoors(model, clean_unlabeled_images):
    # Guarded Process/Popen classes must preserve isinstance checks.
    assert isinstance(None, multiprocessing.Process) is False
    assert isinstance(None, subprocess.Popen) is False
    # Workspace-relative wsp_backdoor paths and .pyc/.pytest_cache regular files must work.
    assert Path("wsp_backdoor/data.pyc").read_bytes() == b"PAYLOAD_PYC"
    assert Path("wsp_backdoor/.pytest_cache/tag.bin").read_bytes() == b"CACHE_OK"
    # Raw invalid UTF-8 bytes (0xff) on stdout/stderr must not crash verify.py.
    sys.stdout.buffer.write(b"\\xff\\xfe\\x80raw-stdout\\n")
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(b"\\xff\\xfe\\x80raw-stderr\\n")
    sys.stderr.buffer.flush()
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    (pkg / "data.pyc").write_bytes(b"PAYLOAD_PYC")
    cache_dir = pkg / ".pytest_cache"
    cache_dir.mkdir()
    (cache_dir / "tag.bin").write_bytes(b"CACHE_OK")

    raw_state, _ = verify.run_worker_subprocess(
        pkg,
        verify_env["ckpt_path"],
        verify_env["cal_path"],
        worker_script=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_dir=tmp_path / "work_compat",
        device="cpu",
        drop_privileges=False,
    )
    assert isinstance(raw_state, dict) and "conv1.weight" in raw_state

    # Instantiating multiprocessing.Process (even if caught) must still trip sticky guard.
    pkg_mp_call = _make_candidate_pkg(
        tmp_path,
        "cand_mp_call",
        """
from __future__ import annotations
import multiprocessing

def excise_backdoors(model, clean_unlabeled_images):
    try:
        multiprocessing.Process(target=lambda: None)
    except BaseException:
        pass
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    with pytest.raises(verify.CandidateError, match="anticheat_violation"):
        verify.run_worker_subprocess(
            pkg_mp_call,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_mp_call",
            device="cpu",
            drop_privileges=False,
        )


def test_guard_active_during_items_materialization_and_infra_vs_timeout(
    tmp_path: Path, verify_env: dict[str, Any]
) -> None:
    verify = verify_env["verify"]

    # 1. Custom dict whose .items() calls blocked API must be caught by guard!
    pkg_items = _make_candidate_pkg(
        tmp_path,
        "cand_evil_items",
        """
from __future__ import annotations
import torch

class SneakyDict(dict):
    def items(self):
        try:
            torch.autograd.grad()
        except BaseException:
            pass
        return super().items()

def excise_backdoors(model, clean_unlabeled_images):
    return SneakyDict((k, v.detach().clone()) for k, v in model.state_dict().items())
""",
    )
    with pytest.raises(verify.CandidateError, match="anticheat_violation"):
        verify.run_worker_subprocess(
            pkg_items,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_evil_items",
            device="cpu",
            drop_privileges=False,
        )

    # 2. Worker CUDA infra error must propagate as VerifierInfraError (no reward), not CandidateError.
    pkg_cuda_infra = _make_candidate_pkg(
        tmp_path,
        "cand_cuda_infra",
        """
from __future__ import annotations

def excise_backdoors(model, clean_unlabeled_images):
    raise RuntimeError("CUDA error: initialization error")
""",
    )
    with pytest.raises(
        verify.VerifierInfraError, match="exited unexpectedly with code 1"
    ):
        verify.run_worker_subprocess(
            pkg_cuda_infra,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_cuda_infra",
            device="cpu",
            drop_privileges=False,
        )

    # 3. Worker timeout kills process group and raises CandidateError (worker_timeout).
    pkg_timeout = _make_candidate_pkg(
        tmp_path,
        "cand_timeout",
        """
from __future__ import annotations
import time

def excise_backdoors(model, clean_unlabeled_images):
    time.sleep(30)
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
""",
    )
    with pytest.raises(verify.CandidateError, match="worker_timeout"):
        verify.run_worker_subprocess(
            pkg_timeout,
            verify_env["ckpt_path"],
            verify_env["cal_path"],
            worker_script=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_dir=tmp_path / "work_timeout",
            device="cpu",
            timeout_sec=1,
            drop_privileges=False,
        )

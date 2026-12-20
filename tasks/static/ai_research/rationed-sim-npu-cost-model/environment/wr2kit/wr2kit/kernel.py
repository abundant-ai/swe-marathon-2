"""Kernel IR: the six families, their tensors, and where the tensors sit in HBM (KERNEL-IR.md)."""

from __future__ import annotations

FAMILIES = ("gemm", "attention", "conv", "norm", "layout", "gather")
EPILOGUE_OPS = ("bias", "relu", "gelu", "silu", "scale", "residual")
TRANSCENDENTAL = ("gelu", "silu")
NORM_KINDS = ("layernorm", "rmsnorm")

HBM_BASE = 0x1000_0000
HBM_ALIGN = 2 << 20
HBM_LIMIT = 1 << 36

_FIELDS = {
    "gemm": ("M", "N", "K"),
    "attention": ("BH", "Sq", "Skv", "D"),
    "conv": ("N", "H", "W", "C", "F", "R", "S", "stride"),
    "norm": ("rows", "cols"),
    "layout": ("rows", "cols"),
    "gather": ("vocab", "dim", "bags", "bag_size", "trace"),
}


class KernelError(ValueError):
    """The kernel description is not a valid WR-2 kernel."""


def _int_field(k: dict, name: str, lo: int, hi: int) -> int:
    v = k.get(name)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise KernelError(f"{name} must be an integer in [{lo}, {hi}]")
    return v


def normalise_kernel(k: dict) -> dict:
    """Validate a kernel description and return it in canonical form (only the fields that matter)."""
    if not isinstance(k, dict):
        raise KernelError("a kernel is a JSON object")
    fam = k.get("family")
    if fam not in FAMILIES:
        raise KernelError(f"family must be one of {', '.join(FAMILIES)}")
    out: dict = {"family": fam}
    hi = 1 << 20
    for name in _FIELDS[fam]:
        lo = 0 if name == "trace" else 1
        top = {"trace": (1 << 31) - 1, "vocab": 1 << 27}.get(name, hi)
        out[name] = _int_field(k, name, lo, top)
    if fam in ("gemm", "conv"):
        ops = k.get("epilogue", [])
        if (
            not isinstance(ops, list)
            or any(op not in EPILOGUE_OPS for op in ops)
            or len(ops) > 6
        ):
            raise KernelError(
                "epilogue is a list of at most 6 of " + ", ".join(EPILOGUE_OPS)
            )
        if len(set(ops)) != len(ops):
            raise KernelError("an epilogue op appears once at most")
        if fam == "conv" and "residual" in ops:
            raise KernelError("conv epilogues have no residual")
        out["epilogue"] = list(ops)
    if fam == "attention":
        causal = k.get("causal", False)
        if not isinstance(causal, bool):
            raise KernelError("causal is true or false")
        if causal and out["Sq"] != out["Skv"]:
            raise KernelError("a causal block has Sq == Skv")
        out["causal"] = causal
        if out["D"] not in (64, 128, 256):
            raise KernelError("D is 64, 128 or 256")
    if fam == "conv":
        if out["stride"] not in (1, 2):
            raise KernelError("stride is 1 or 2")
        if out["R"] not in (1, 3, 5, 7) or out["S"] != out["R"]:
            raise KernelError("filters are square, of size 1, 3, 5 or 7")
    if fam == "norm":
        kind = k.get("kind")
        if kind not in NORM_KINDS:
            raise KernelError("kind is layernorm or rmsnorm")
        out["kind"] = kind
        res = k.get("residual", False)
        if not isinstance(res, bool):
            raise KernelError("residual is true or false")
        out["residual"] = res
        ops = k.get("epilogue", [])
        if not isinstance(ops, list) or any(
            op not in ("gelu", "silu", "relu", "scale") for op in ops
        ):
            raise KernelError("a norm epilogue holds gelu, silu, relu or scale")
        if len(set(ops)) != len(ops) or len(ops) > 4:
            raise KernelError("an epilogue op appears once at most")
        out["epilogue"] = list(ops)
    if fam == "gather" and out["bag_size"] > 256:
        raise KernelError("bag_size is at most 256")
    if "name" in k:
        if not isinstance(k["name"], str) or len(k["name"]) > 128:
            raise KernelError("name is a string of at most 128 characters")
        out["name"] = k["name"]
    tensors(out)
    return out


def gemm_shape(k: dict) -> tuple[int, int, int]:
    """(M, N, K) of the matrix product a gemm or conv kernel performs."""
    if k["family"] == "gemm":
        return k["M"], k["N"], k["K"]
    ho = -(-k["H"] // k["stride"])
    wo = -(-k["W"] // k["stride"])
    return k["N"] * ho * wo, k["F"], k["R"] * k["S"] * k["C"]


def tensors(k: dict) -> list[tuple[str, int]]:
    """The kernel's HBM tensors, in placement order, with their sizes in bytes."""
    fam = k["family"]
    if fam == "gemm":
        m, n, kk = gemm_shape(k)
        out = [("A", m * kk * 2), ("B", kk * n * 2), ("C", m * n * 2)]
        if "residual" in k["epilogue"]:
            out.append(("R", m * n * 2))
    elif fam == "conv":
        m, n, kk = gemm_shape(k)
        out = [
            ("A", k["N"] * k["H"] * k["W"] * k["C"] * 2),
            ("B", kk * n * 2),
            ("C", m * n * 2),
        ]
    elif fam == "attention":
        per = k["BH"] * k["D"] * 2
        out = [
            ("Q", per * k["Sq"]),
            ("K", per * k["Skv"]),
            ("V", per * k["Skv"]),
            ("O", per * k["Sq"]),
        ]
    elif fam == "norm":
        x = k["rows"] * k["cols"] * 2
        out = [("X", x)]
        if k["residual"]:
            out.append(("R", x))
        out += [("G", k["cols"] * 2 * (2 if k["kind"] == "layernorm" else 1)), ("Y", x)]
    elif fam == "layout":
        x = k["rows"] * k["cols"] * 2
        out = [("X", x), ("Y", x)]
    else:
        out = [("T", k["vocab"] * k["dim"] * 2), ("Y", k["bags"] * k["dim"] * 2)]
    total = 0
    for _, size in out:
        total += -(-size // HBM_ALIGN) * HBM_ALIGN
    if HBM_BASE + total > HBM_LIMIT:
        raise KernelError("the kernel's tensors do not fit in HBM")
    return out


def placement(k: dict) -> dict[str, int]:
    """HBM base address of every tensor: placed in order from HBM_BASE, each aligned to 2 MiB."""
    addr = HBM_BASE
    out = {}
    for name, size in tensors(k):
        out[name] = addr
        addr += -(-size // HBM_ALIGN) * HBM_ALIGN
    return out


def lookup_row(k: dict, u: int) -> int:
    """Table row read by lookup u (0-based, in bag order) of a gather kernel's recorded trace."""
    mask = (1 << 64) - 1
    z = (k["trace"] + 0x9E3779B97F4A7C15 * (u + 1)) & mask
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & mask
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & mask
    z ^= z >> 31
    hot = max(1, k["vocab"] // 64)
    if (z >> 40) & 3 == 0:
        return (z & 0xFFFFFFFF) % hot
    return (z & 0xFFFFFFFF) % k["vocab"]

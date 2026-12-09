"""Schedules: the knob domain, defaults, canonical form and legality (SCHEDULE.md)."""

from __future__ import annotations

import json

from .kernel import gemm_shape

TILE_VALUES = {
    "gemm": {
        "m": (32, 64, 128, 192, 256, 384, 512),
        "n": (64, 128, 192, 256, 384, 512),
        "k": (64, 128, 256, 384, 512, 768, 1024),
    },
    "conv": {
        "m": (32, 64, 128, 192, 256, 384, 512),
        "n": (64, 128, 192, 256, 384, 512),
        "k": (64, 128, 256, 384, 512, 768, 1024),
    },
    "attention": {"q": (32, 64, 128, 256), "kv": (64, 128, 256, 512)},
    "norm": {"rows": (8, 16, 32, 64, 128, 256)},
    "layout": {
        "rows": (16, 32, 64, 128, 256, 512),
        "cols": (16, 32, 64, 128, 256, 512),
    },
    "gather": {"bags": (4, 8, 16, 32, 64, 128)},
}
LOOP_LETTERS = {
    "gemm": "mnk",
    "conv": "mnk",
    "attention": "bqk",
    "norm": "r",
    "layout": "rc",
    "gather": "b",
}
STREAMS = {
    "gemm": ("A", "B", "R", "C"),
    "conv": ("A", "B", "C"),
    "attention": ("Q", "K", "V", "O"),
    "norm": ("X", "R", "G", "Y"),
    "layout": ("X", "Y"),
    "gather": ("T", "Y"),
}
DESC_VALUES = (512, 1024, 2048, 4096, 8192, 16384, 32768, 65536)
PAD_VALUES = tuple(range(0, 513, 64))
BUFFERING_VALUES = (1, 2, 3, 4)
KSPLIT_VALUES = (1, 2, 4)
SYNC_VALUES = (1, 2, 4)
MAX_QUEUES = 6
MAX_ITERATIONS = 16384

REASONS = (
    "kernel-invalid",
    "tile-not-allowed",
    "tile-not-dividing",
    "loop-order-invalid",
    "too-many-iterations",
    "sbuf-overflow",
    "psum-overflow",
    "ksplit-invalid",
    "sync-invalid",
    "dma-map-invalid",
    "value-out-of-domain",
    "option-not-applicable",
)


class ScheduleError(ValueError):
    """A schedule that is not legal for its kernel; `reason` is one of REASONS."""

    def __init__(self, reason: str, detail: str):
        assert reason in REASONS
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def kernel_streams(k: dict) -> tuple[str, ...]:
    """Names of the kernel's DMA streams (a gemm without residual has no R, a norm without one none)."""
    names = STREAMS[k["family"]]
    if k["family"] == "gemm" and "residual" not in k["epilogue"]:
        names = tuple(n for n in names if n != "R")
    if k["family"] == "norm" and not k["residual"]:
        names = tuple(n for n in names if n != "R")
    return names


def tile_dims(k: dict) -> dict[str, int]:
    """The extent each tile key divides."""
    fam = k["family"]
    if fam in ("gemm", "conv"):
        m, n, kk = gemm_shape(k)
        return {"m": m, "n": n, "k": kk}
    if fam == "attention":
        return {"q": k["Sq"], "kv": k["Skv"]}
    if fam == "norm":
        return {"rows": k["rows"]}
    if fam == "layout":
        return {"rows": k["rows"], "cols": k["cols"]}
    return {"bags": k["bags"]}


def _need_int(v, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ScheduleError("value-out-of-domain", f"{name} must be an integer")
    return v


def normalise_schedule(k: dict, s: dict) -> dict:
    """Fill defaults and check every value against the domain. Legality that needs the lowering
    (SBUF and PSUM capacity) is checked by plan.lower()."""
    if not isinstance(s, dict):
        raise ScheduleError("value-out-of-domain", "a schedule is a JSON object")
    fam = k["family"]
    known = {
        "tile",
        "loop_order",
        "buffering",
        "dma",
        "pad",
        "preload",
        "ksplit",
        "sync",
    }
    extra = set(s) - known
    if extra:
        raise ScheduleError("value-out-of-domain", f"unknown keys {sorted(extra)}")
    tile = s.get("tile")
    if not isinstance(tile, dict) or set(tile) != set(TILE_VALUES[fam]):
        raise ScheduleError(
            "tile-not-allowed", f"tile has exactly the keys {sorted(TILE_VALUES[fam])}"
        )
    dims = tile_dims(k)
    out_tile = {}
    for key, allowed in TILE_VALUES[fam].items():
        v = _need_int(tile[key], f"tile.{key}")
        if v not in allowed:
            raise ScheduleError(
                "tile-not-allowed", f"tile.{key} = {v} is not one of {allowed}"
            )
        if dims[key] % v:
            raise ScheduleError(
                "tile-not-dividing", f"tile.{key} = {v} does not divide {dims[key]}"
            )
        out_tile[key] = v
    if fam == "conv" and k["C"] % out_tile["k"] and out_tile["k"] % k["C"]:
        raise ScheduleError(
            "tile-not-dividing",
            f"tile.k = {out_tile['k']} and C = {k['C']}: one must divide the other",
        )
    order = s.get("loop_order", LOOP_LETTERS[fam])
    if not isinstance(order, str) or sorted(order) != sorted(LOOP_LETTERS[fam]):
        raise ScheduleError(
            "loop-order-invalid",
            f"loop_order is a permutation of {LOOP_LETTERS[fam]!r}",
        )
    buffering = _need_int(s.get("buffering", 2), "buffering")
    if buffering not in BUFFERING_VALUES:
        raise ScheduleError("value-out-of-domain", "buffering is 1, 2, 3 or 4")
    pad = _need_int(s.get("pad", 0), "pad")
    if pad not in PAD_VALUES:
        raise ScheduleError(
            "value-out-of-domain", "pad is a multiple of 64 from 0 to 512"
        )
    pe_family = fam in ("gemm", "conv", "attention")
    preload = s.get("preload", False)
    if not isinstance(preload, bool):
        raise ScheduleError("value-out-of-domain", "preload is true or false")
    if preload and not pe_family:
        raise ScheduleError(
            "option-not-applicable", "preload applies to gemm, conv and attention"
        )
    ksplit = _need_int(s.get("ksplit", 1), "ksplit")
    if ksplit not in KSPLIT_VALUES:
        raise ScheduleError("value-out-of-domain", "ksplit is 1, 2 or 4")
    if ksplit != 1 and fam not in ("gemm", "conv"):
        raise ScheduleError("option-not-applicable", "ksplit applies to gemm and conv")
    if fam in ("gemm", "conv") and ksplit > dims["k"] // out_tile["k"]:
        raise ScheduleError("ksplit-invalid", "ksplit is at most the number of k tiles")
    sync = _need_int(s.get("sync", 1), "sync")
    if sync not in SYNC_VALUES:
        raise ScheduleError("value-out-of-domain", "sync is 1, 2 or 4")
    if sync != 1 and fam == "attention":
        raise ScheduleError(
            "sync-invalid", "attention kernels synchronise per tile (sync 1)"
        )
    dma = s.get("dma", {})
    if not isinstance(dma, dict) or set(dma) - {"queues", "map", "desc_bytes"}:
        raise ScheduleError(
            "value-out-of-domain", "dma holds queues, map and desc_bytes"
        )
    queues = _need_int(dma.get("queues", 1), "dma.queues")
    if not 1 <= queues <= MAX_QUEUES:
        raise ScheduleError("value-out-of-domain", "dma.queues is 1 to 6")
    desc = _need_int(dma.get("desc_bytes", 4096), "dma.desc_bytes")
    if desc not in DESC_VALUES:
        raise ScheduleError(
            "value-out-of-domain", f"dma.desc_bytes is one of {DESC_VALUES}"
        )
    names = kernel_streams(k)
    qmap = dma.get("map", {n: 0 for n in names})
    if not isinstance(qmap, dict) or set(qmap) != set(names):
        raise ScheduleError(
            "dma-map-invalid", f"dma.map assigns exactly the streams {list(names)}"
        )
    out_map = {}
    for n in names:
        q = qmap[n]
        if isinstance(q, bool) or not isinstance(q, int) or not 0 <= q < queues:
            raise ScheduleError(
                "dma-map-invalid", f"stream {n} must go to a queue in [0, {queues})"
            )
        out_map[n] = q
    return {
        "tile": out_tile,
        "loop_order": order,
        "buffering": buffering,
        "dma": {"queues": queues, "map": out_map, "desc_bytes": desc},
        "pad": pad,
        "preload": preload,
        "ksplit": ksplit,
        "sync": sync,
    }


def canonical_text(k: dict, s: dict) -> str:
    """The canonical JSON text of a normalised (kernel, schedule) pair, the kernel's name left out;
    two equal texts are the same job."""
    body = {key: v for key, v in k.items() if key != "name"}
    return json.dumps(
        {"kernel": body, "schedule": s}, sort_keys=True, separators=(",", ":")
    )


def _next_allowed(values: tuple, v: int, step: int, dim: int) -> int | None:
    i = values.index(v) + step
    while 0 <= i < len(values):
        if dim % values[i] == 0:
            return values[i]
        i += step
    return None


def neighbours(k: dict, s: dict) -> list[tuple[str, dict]]:
    """Schedules one knob away from s, each with a short description of the move. Only domain
    checks are applied; pass each through plan.lower() for the capacity rules."""
    fam = k["family"]
    out: list[tuple[str, dict]] = []

    def variant(desc: str, change) -> None:
        t = json.loads(json.dumps(s))
        change(t)
        try:
            t = normalise_schedule(k, t)
        except ScheduleError:
            return
        if t != s:
            out.append((desc, t))

    dims = tile_dims(k)
    for key, values in TILE_VALUES[fam].items():
        for step in (-1, 1):
            nv = _next_allowed(values, s["tile"][key], step, dims[key])
            if nv is not None:
                variant(
                    f"tile.{key} {s['tile'][key]}->{nv}",
                    lambda t, key=key, nv=nv: t["tile"].__setitem__(key, nv),
                )
    order = s["loop_order"]
    for i in range(len(order) - 1):
        swapped = order[:i] + order[i + 1] + order[i] + order[i + 2 :]
        variant(
            f"loop_order {order}->{swapped}",
            lambda t, o=swapped: t.__setitem__("loop_order", o),
        )
    for step in (-1, 1):
        b = s["buffering"] + step
        variant(
            f"buffering {s['buffering']}->{b}",
            lambda t, b=b: t.__setitem__("buffering", b),
        )
        p = s["pad"] + 64 * step
        variant(f"pad {s['pad']}->{p}", lambda t, p=p: t.__setitem__("pad", p))
    for factor in (0.5, 2):
        d = int(s["dma"]["desc_bytes"] * factor)
        variant(
            f"desc_bytes {s['dma']['desc_bytes']}->{d}",
            lambda t, d=d: t["dma"].__setitem__("desc_bytes", d),
        )
    if fam in ("gemm", "conv", "attention"):
        variant(
            f"preload {s['preload']}->{not s['preload']}",
            lambda t: t.__setitem__("preload", not t["preload"]),
        )
    for key, values in (("ksplit", KSPLIT_VALUES), ("sync", SYNC_VALUES)):
        i = values.index(s[key])
        for j in (i - 1, i + 1):
            if 0 <= j < len(values):
                variant(
                    f"{key} {s[key]}->{values[j]}",
                    lambda t, key=key, v=values[j]: t.__setitem__(key, v),
                )
    queues = s["dma"]["queues"]
    qmap = s["dma"]["map"]
    for name in sorted(qmap):
        for q in range(queues):
            if q != qmap[name]:
                variant(
                    f"map.{name} {qmap[name]}->{q}",
                    lambda t, n=name, q=q: t["dma"]["map"].__setitem__(n, q),
                )
        if queues < MAX_QUEUES:

            def grow(t, n=name):
                t["dma"]["queues"] += 1
                t["dma"]["map"][n] = t["dma"]["queues"] - 1

            variant(f"queues {queues}->{queues + 1} with {name} on the new queue", grow)
    if queues > 1 and (queues - 1) not in qmap.values():
        variant(
            f"queues {queues}->{queues - 1}",
            lambda t: t["dma"].__setitem__("queues", queues - 1),
        )
    return out

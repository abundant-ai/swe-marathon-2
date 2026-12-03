"""Lowering: a kernel and a legal schedule become the loop nest, DMA streams, PE and VE work that
the WR-2 executes (KERNEL-IR.md section 3, SCHEDULE.md sections 3-4). Nothing here estimates time."""

from __future__ import annotations

from dataclasses import dataclass, field

from .kernel import TRANSCENDENTAL, gemm_shape, placement
from .schedule import LOOP_LETTERS, MAX_ITERATIONS, ScheduleError, kernel_streams

SBUF_BYTES = 16 << 20
SBUF_SLOT_ALIGN = 512
PSUM_BYTES = 2 << 20
LOOP_NAMES = {"m": "m", "n": "n", "k": "k", "b": "b", "q": "q", "r": "r", "c": "c"}


@dataclass
class Stream:
    name: str
    role: str  # "load", "store" or "scratch"
    queue: int = 0
    desc: int = 4096
    slots: int = 1
    split: bool = False
    rows: int = 0
    row_bytes: int = 0
    pitch: int = 0
    run: int = 0
    nruns: int = 0
    hstride: int = 0
    base: int = 0
    coef: dict = field(
        default_factory=dict
    )  # loop letter -> bytes per step of that loop's index
    vocab: int = 0
    trace: int = 0
    sbuf: list = field(default_factory=list)  # base address of each SBUF slot

    @property
    def deps(self) -> tuple[str, ...]:
        return tuple(sorted(self.coef))

    @property
    def tile_bytes(self) -> int:
        return self.run * self.nruns


@dataclass
class Pe:
    phase: int
    a: str
    b: str
    m: int
    n: int
    k: int


@dataclass
class VeWork:
    read: str | None  # SBUF stream read, or None
    psum: bool
    m: int
    n: int
    simple: int = 0
    fma: int = 0
    trans: int = 0
    rrows: int = 0
    rlen: int = 0
    tlines: int = 0


@dataclass
class Plan:
    family: str
    loops: list  # [(letter, extent)], outermost first
    reduction: set
    causal: tuple | None  # (q letter, kv letter, tile q, tile kv)
    ksplit: int
    preload: bool
    sync: int
    streams: list
    pe: list
    ve: VeWork | None
    epi: VeWork
    store: str

    def stream(self, name: str) -> Stream:
        for s in self.streams:
            if s.name == name:
                return s
        raise KeyError(name)

    @property
    def iterations(self) -> int:
        n = 1
        for _, e in self.loops:
            n *= e
        return n


def _epilogue_work(ops: list, elems: int) -> tuple[int, int]:
    simple = elems  # the final cast to bf16
    trans = 0
    for op in ops:
        if op in TRANSCENDENTAL:
            trans += elems
        else:
            simple += elems
    return simple, trans


def lower(k: dict, s: dict) -> Plan:
    """Lower a normalised kernel and schedule; raises ScheduleError for the capacity rules."""
    fam = k["family"]
    t = s["tile"]
    hbm = placement(k)
    pad = s["pad"]
    qmap = s["dma"]["map"]
    desc = s["dma"]["desc_bytes"]
    order = s["loop_order"]
    streams: list[Stream] = []

    def mk(
        name,
        role,
        rows,
        row_bytes,
        run,
        nruns,
        hstride,
        coef,
        split=False,
        vocab=0,
        trace=0,
    ):
        st = Stream(
            name=name,
            role=role,
            queue=qmap.get(name, 0),
            desc=desc,
            split=split,
            rows=rows,
            row_bytes=row_bytes,
            pitch=row_bytes + pad,
            run=run,
            nruns=nruns,
            hstride=hstride,
            base=hbm.get(name, 0),
            coef={key: v for key, v in coef.items() if v},
            vocab=vocab,
            trace=trace,
        )
        streams.append(st)
        return st

    pe: list[Pe] = []
    ve = None
    reduction: set = set()
    causal = None
    if fam in ("gemm", "conv"):
        M, N, K = gemm_shape(k)
        tm, tn, tk = t["m"], t["n"], t["k"]
        extents = {"m": M // tm, "n": N // tn, "k": K // tk}
        reduction = {"k"}
        if fam == "gemm":
            mk(
                "A",
                "load",
                tm,
                tk * 2,
                tk * 2,
                tm,
                K * 2,
                {"m": tm * K * 2, "k": tk * 2},
                split=True,
            )
        else:
            C, W, stride = k["C"], k["W"], k["stride"]
            pixel = stride * C * 2
            if tk <= C:
                run, nruns, kstep = tk * 2, tm, tk * 2
            else:
                run, nruns, kstep = C * 2, tm * (tk // C), (tk // C) * W * C * 2
            mk(
                "A",
                "load",
                tm,
                tk * 2,
                run,
                nruns,
                pixel,
                {"m": tm * pixel, "k": kstep},
                split=True,
            )
        mk("B", "load", tk, tn * 2, tn * 2, tk, N * 2, {"k": tk * N * 2, "n": tn * 2})
        has_res = "residual" in k["epilogue"]
        if has_res:
            mk(
                "R",
                "load",
                tm,
                tn * 2,
                tn * 2,
                tm,
                N * 2,
                {"m": tm * N * 2, "n": tn * 2},
            )
        mk("C", "store", tm, tn * 2, tn * 2, tm, N * 2, {"m": tm * N * 2, "n": tn * 2})
        pe.append(Pe(0, "A", "B", tm, tn, tk))
        simple, trans = _epilogue_work(k["epilogue"], tm * tn)
        epi = VeWork("R" if has_res else None, True, tm, tn, simple=simple, trans=trans)
        store = "C"
    elif fam == "attention":
        D, Sq, Skv = k["D"], k["Sq"], k["Skv"]
        tq, tkv = t["q"], t["kv"]
        extents = {"b": k["BH"], "q": Sq // tq, "k": Skv // tkv}
        reduction = {"k"}
        mk("Q", "load", tq, D * 2, D * 2, tq, D * 2, {"b": Sq * D * 2, "q": tq * D * 2})
        mk(
            "K",
            "load",
            D,
            tkv * 2,
            tkv * 2,
            D,
            Skv * 2,
            {"b": D * Skv * 2, "k": tkv * 2},
        )
        mk(
            "V",
            "load",
            tkv,
            D * 2,
            D * 2,
            tkv,
            D * 2,
            {"b": Skv * D * 2, "k": tkv * D * 2},
        )
        mk("P", "scratch", tq, tkv * 2, 0, 0, 0, {})
        mk(
            "O",
            "store",
            tq,
            D * 2,
            D * 2,
            tq,
            D * 2,
            {"b": Sq * D * 2, "q": tq * D * 2},
        )
        pe.append(Pe(0, "Q", "K", tq, tkv, D))
        pe.append(Pe(1, "P", "V", tq, D, tkv))
        ve = VeWork(
            None,
            True,
            tq,
            tkv,
            simple=3 * tq * tkv,
            fma=tq * D,
            trans=tq * tkv,
            rrows=2 * tq,
            rlen=tkv,
        )
        epi = VeWork(None, True, tq, D, simple=2 * tq * D, trans=tq)
        if k["causal"]:
            causal = ("q", "k", tq, tkv)
        store = "O"
    elif fam == "norm":
        rows, cols = k["rows"], k["cols"]
        tr = t["rows"]
        extents = {"r": rows // tr}
        row = cols * 2
        mk("X", "load", tr, row, row, tr, row, {"r": tr * row}, split=True)
        if k["residual"]:
            mk("R", "load", tr, row, row, tr, row, {"r": tr * row}, split=True)
        g_rows = 2 if k["kind"] == "layernorm" else 1
        mk("G", "load", g_rows, row, row, g_rows, row, {})
        mk("Y", "store", tr, row, row, tr, row, {"r": tr * row})
        elems = tr * cols
        e_simple, e_trans = _epilogue_work(k["epilogue"], elems)
        if k["kind"] == "layernorm":
            epi = VeWork(
                "X",
                False,
                tr,
                cols,
                simple=e_simple,
                fma=4 * elems,
                trans=tr + e_trans,
                rrows=2 * tr,
                rlen=cols,
            )
        else:
            epi = VeWork(
                "X",
                False,
                tr,
                cols,
                simple=e_simple,
                fma=3 * elems,
                trans=tr + e_trans,
                rrows=tr,
                rlen=cols,
            )
        if k["residual"]:
            epi.simple += elems
        store = "Y"
    elif fam == "layout":
        rows, cols = k["rows"], k["cols"]
        tr, tc = t["rows"], t["cols"]
        extents = {"r": rows // tr, "c": cols // tc}
        mk(
            "X",
            "load",
            tr,
            tc * 2,
            tc * 2,
            tr,
            cols * 2,
            {"r": tr * cols * 2, "c": tc * 2},
            split=True,
        )
        mk(
            "Y",
            "store",
            tc,
            tr * 2,
            tr * 2,
            tc,
            rows * 2,
            {"r": tr * 2, "c": tc * rows * 2},
        )
        epi = VeWork("X", False, tr, tc, tlines=tr * -(-(tc * 2) // 64))
        store = "Y"
    else:
        dim, L = k["dim"], k["bag_size"]
        tb = t["bags"]
        extents = {"b": k["bags"] // tb}
        row = dim * 2
        mk(
            "T",
            "load",
            tb * L,
            row,
            row,
            tb * L,
            row,
            {"b": 1},
            split=True,
            vocab=k["vocab"],
            trace=k["trace"],
        )
        mk("Y", "store", tb, row, row, tb, row, {"b": tb * row})
        epi = VeWork("T", False, tb * L, dim, simple=tb * (L - 1) * dim + tb * dim)
        store = "Y"

    loops = [(ch, extents[ch]) for ch in order]
    iterations = 1
    for _, e in loops:
        iterations *= e
    if iterations > MAX_ITERATIONS:
        raise ScheduleError(
            "too-many-iterations", f"{iterations} iterations; at most {MAX_ITERATIONS}"
        )
    for st in streams:
        if st.rows > 4096 or st.row_bytes > 65536:
            raise ScheduleError(
                "sbuf-overflow",
                f"stream {st.name}: a tile is at most 4096 rows of 64 KiB",
            )
        if st.split and s["sync"] > 1 and st.rows % s["sync"]:
            raise ScheduleError(
                "sync-invalid",
                f"stream {st.name}'s {st.rows} rows do not split {s['sync']} ways",
            )

    # PSUM: one accumulator per output tile visited between two steps of the reduction loop
    if pe:
        inner = 1
        seen_k = False
        for ch, e in loops:
            if seen_k and ch not in reduction:
                inner *= e
            if ch in reduction:
                seen_k = True
        if fam == "attention":
            per = (t["q"] * t["kv"] + t["q"] * k["D"]) * 4
        else:
            per = t["m"] * t["n"] * 4 * s["ksplit"]
        if per * inner > PSUM_BYTES:
            raise ScheduleError(
                "psum-overflow",
                f"{per * inner} bytes of accumulators; PSUM holds {PSUM_BYTES}",
            )

    # SBUF allocator: streams in the family's order, each slot back to back on 512-byte boundaries
    cursor = 0
    for st in streams:
        st.slots = {"load": s["buffering"], "store": 2, "scratch": 1}[st.role]
        st.sbuf = []
        for _ in range(st.slots):
            base = -(-cursor // SBUF_SLOT_ALIGN) * SBUF_SLOT_ALIGN
            st.sbuf.append(base)
            cursor = base + st.rows * st.pitch
    if cursor > SBUF_BYTES:
        raise ScheduleError(
            "sbuf-overflow", f"{cursor} bytes of SBUF tiles; SBUF holds {SBUF_BYTES}"
        )

    names = set(kernel_streams(k))
    assert names == {st.name for st in streams if st.role != "scratch"}
    assert "".join(sorted(order)) == "".join(sorted(LOOP_LETTERS[fam]))
    return Plan(
        family=fam,
        loops=loops,
        reduction=reduction,
        causal=causal,
        ksplit=s["ksplit"],
        preload=s["preload"],
        sync=s["sync"],
        streams=streams,
        pe=pe,
        ve=ve,
        epi=epi,
        store=store,
    )


def traffic(plan: Plan) -> dict[str, int]:
    """Bytes each stream moves over the whole kernel, following the reload rule: a load stream's
    tile is fetched again whenever an index it depends on changes from one iteration to the next."""
    out = {}
    for st in plan.streams:
        if st.role == "scratch":
            continue
        out[st.name] = transfers(plan, st) * st.tile_bytes
    return out


def transfers(plan: Plan, st: Stream) -> int:
    """How many times a stream's tile is moved (loads: fetches; stores: output tiles written)."""
    count = 0
    prev = None
    for idx in iterate(plan):
        if st.role == "store":
            if completes(plan, idx):
                count += 1
            continue
        key = tuple(idx[ch] for ch in st.deps)
        if key != prev:
            count += 1
            prev = key
    return count


def iterate(plan: Plan):
    """The iteration space in execution order, as {loop letter: index}; skipped causal steps omitted."""
    letters = [ch for ch, _ in plan.loops]
    ext = [e for _, e in plan.loops]
    idx = [0] * len(ext)
    total = plan.iterations
    for _ in range(total):
        cur = dict(zip(letters, idx))
        if (
            plan.causal is None
            or cur["k"] * plan.causal[3]
            <= cur["q"] * plan.causal[2] + plan.causal[2] - 1
        ):
            yield cur
        for level in range(len(ext) - 1, -1, -1):
            idx[level] += 1
            if idx[level] < ext[level]:
                break
            idx[level] = 0


def completes(plan: Plan, idx: dict) -> bool:
    """Whether an iteration is the last step of the reduction for its output tile."""
    for ch, e in plan.loops:
        if ch not in plan.reduction:
            continue
        last = e - 1
        if plan.causal is not None and ch == "k":
            last = min(
                last, (idx["q"] * plan.causal[2] + plan.causal[2] - 1) // plan.causal[3]
            )
        if idx[ch] != last:
            return False
    return True

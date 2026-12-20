"""Write a lowered plan as the job card the timing model reads."""

from __future__ import annotations

from wr2kit.plan import Plan

ROLE = {"load": 0, "store": 1, "scratch": 2}


def _line(*fields) -> str:
    return " ".join(str(f) for f in fields)


def card(plan: Plan) -> str:
    letters = [ch for ch, _ in plan.loops]
    ids = {st.name: i for i, st in enumerate(plan.streams)}
    lines = ["wr2card 1", _line("loops", len(letters), *(e for _, e in plan.loops))]
    lines.append(
        _line(
            "red", sum(1 << i for i, ch in enumerate(letters) if ch in plan.reduction)
        )
    )
    if plan.causal is None:
        lines.append("causal -1 -1 0 0")
    else:
        q, kv = letters.index("q"), letters.index("k")
        lines.append(_line("causal", q, kv, plan.causal[2], plan.causal[3]))
    lines.append(_line("opts", plan.ksplit, 1 if plan.preload else 0, plan.sync))
    for st in plan.streams:
        depmask = sum(1 << i for i, ch in enumerate(letters) if ch in st.coef)
        lines.append(
            _line(
                "stream",
                ids[st.name],
                ROLE[st.role],
                st.queue,
                st.desc,
                st.slots,
                1 if st.split else 0,
                st.rows,
                st.row_bytes,
                st.pitch,
                st.run,
                st.nruns,
                st.hstride,
                st.base,
                depmask,
                *(st.coef.get(ch, 0) for ch in letters),
                st.vocab,
                st.trace,
                *(st.sbuf + [0, 0, 0, 0])[:4],
            )
        )
    for p in plan.pe:
        lines.append(_line("pe", p.phase, ids[p.a], ids[p.b], p.m, p.n, p.k))
    for key, w in (("ve", plan.ve), ("epi", plan.epi)):
        if w is None:
            continue
        read = ids[w.read] if w.read else -1
        lines.append(
            _line(
                key,
                read,
                1 if w.psum else 0,
                w.m,
                w.n,
                w.simple,
                w.fma,
                w.trans,
                w.rrows,
                w.rlen,
                w.tlines,
            )
        )
    lines.append(_line("store", ids[plan.store]))
    lines.append("end")
    return "\n".join(lines) + "\n"

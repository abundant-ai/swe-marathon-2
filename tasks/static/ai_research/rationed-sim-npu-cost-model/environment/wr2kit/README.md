# wr2kit

Python tools for WR-2 kernels and schedules (`/app/docs/KERNEL-IR.md`, `/app/docs/SCHEDULE.md`).
Importable as `wr2kit` from any Python on this machine. It is installed on this machine only: a
program meant to run elsewhere needs its own copy of the package.

```python
import wr2kit

k, s, plan = wr2kit.check(
    kernel, schedule
)  # normalise both and lower; raises on an illegal pair
(
    plan.loops,
    plan.streams,
    plan.pe,
    plan.ve,
    plan.epi,
)  # the lowered loop nest, transfers and work
wr2kit.traffic(plan)  # bytes each stream moves under the reload rule
wr2kit.neighbours(k, s)  # schedules one setting away, with a description
wr2kit.canonical_text(k, s)  # the canonical form the simulator service keys on
wr2kit.lookup_row(k, u)  # table row of lookup u of a gather kernel
```

`KernelError` and `ScheduleError` (with `.reason`, one of `wr2kit.REASONS`) report illegal input.
Nothing here estimates time.

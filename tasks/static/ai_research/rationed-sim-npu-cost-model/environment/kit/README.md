# WR-2 measurement kit

Measurements the architecture team ran on the simulator for the compiler bring-up review: 40
kernels from our model zoo (vision transformers, a speech conformer and a small recommender),
each with 20 schedules and the cycle count the simulator reported for each.

`kernels/NN-name.json` holds one kernel:

```json
{"kernel": {...}, "measured": [{"schedule": {...}, "cycles": 1234567}, ...]}
```

The review drew its schedules at random from a reduced grid: tile sizes that are powers of two,
1, 2 or 4 DMA queues, descriptors of 4, 16 or 64 KiB, padding of 0 or 128 bytes, buffering of 1
or 2, `preload` on or off, `ksplit` and `sync` at 1. Every other legal value of `SCHEDULE.md` is
just as valid; the review did not cover it.

# WR-2 schedules

A schedule says how the compiler runs one kernel: tile sizes, loop order, buffering, DMA queue
use, SBUF padding and a few engine options. It is a JSON object. `wr2kit.normalise_schedule`
checks it against the domain below and fills defaults; `wr2kit.lower` applies the capacity rules
and the SBUF allocator. A schedule the simulator service refuses is refused for one of the twelve
reasons in section 5.

## 1. Settings

| Key | Values | Default | Applies to |
| --- | --- | --- | --- |
| `tile` | object with the family's tile keys (below) | required | all |
| `loop_order` | a permutation of the family's loop letters | the letters in the order below | all |
| `buffering` | 1, 2, 3, 4: SBUF slots per load stream | 2 | all |
| `dma.queues` | 1-6 | 1 | all |
| `dma.map` | stream name to queue index, every stream of the kernel, each below `dma.queues` | every stream on queue 0 | all |
| `dma.desc_bytes` | 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536 | 4096 | all |
| `pad` | 0, 64, 128, ..., 512 bytes added to every SBUF tile row | 0 | all |
| `preload` | true, false | false | gemm, conv, attention |
| `ksplit` | 1, 2, 4: partial PSUM accumulators per output | 1 | gemm, conv |
| `sync` | 1, 2, 4: parts per splittable transfer and its consumers | 1 | all but attention |

`preload` false, `ksplit` 1 and `sync` 1 are accepted on every family, and the normalised form of
every schedule carries all three. Only a value other than these on a family it does not apply to
is refused.

Tile keys, allowed values, and loop letters (KERNEL-IR.md section 3):

| Family | Tile keys and values | Loop letters |
| --- | --- | --- |
| gemm, conv | `m`: 32, 64, 128, 192, 256, 384, 512; `n`: 64, 128, 192, 256, 384, 512; `k`: 64, 128, 256, 384, 512, 768, 1024 | `mnk` |
| attention | `q`: 32, 64, 128, 256; `kv`: 64, 128, 256, 512 | `bqk` |
| norm | `rows`: 8, 16, 32, 64, 128, 256 | `r` |
| layout | `rows`, `cols`: 16, 32, 64, 128, 256, 512 | `rc` |
| gather | `bags`: 4, 8, 16, 32, 64, 128 | `b` |

Every tile size must divide the dimension it tiles (gemm/conv: `M`, `N`, `K` of the implicit
GEMM; attention: `Sq`, `Skv`; norm: `rows`; layout: `rows`, `cols`; gather: `bags`). For conv,
`tile.k` must also divide the input channel count `C`, or be a multiple of it.

Stream names per family (for `dma.map`): gemm `A`, `B`, `C` and `R` with a residual; conv `A`,
`B`, `C`; attention `Q`, `K`, `V`, `O`; norm `X`, `G`, `Y` and `R` with a residual; layout `X`,
`Y`; gather `T`, `Y`.

## 2. Example

```json
{
  "tile": {"m": 128, "n": 256, "k": 512},
  "loop_order": "mnk",
  "buffering": 2,
  "dma": {"queues": 2, "map": {"A": 0, "B": 1, "C": 0}, "desc_bytes": 8192},
  "pad": 64,
  "preload": true,
  "ksplit": 1,
  "sync": 1
}
```

## 3. Capacity rules

- **Iterations:** the loop nest has at most 16,384 iterations (the product of the extents,
  skipped causal iterations included).
- **Tile shape:** every stream's tile is at most 4,096 rows of at most 64 KiB.
- **sync:** every splittable stream's row count is divisible by `sync`.
- **ksplit:** at most the number of `k` tiles.
- **PSUM:** PSUM must hold one accumulator for every output tile visited between two steps of the
  reduction loop. With `inner` the product of the extents of the non-reduction loops that come
  after the reduction loop in `loop_order` (1 if none), the footprint is
  `inner * tm * tn * 4 * ksplit` bytes (gemm, conv) or `inner * (tq * tkv + tq * D) * 4` bytes
  (attention), and must be at most 2 MiB.
- **SBUF:** the allocator below must fit in 16 MiB.

## 4. SBUF allocator

Streams are allocated in stream order (KERNEL-IR.md section 3). A load stream gets `buffering`
slots, the store stream 2, the attention scratch `P` 1. Each slot holds `rows` rows at a pitch of
`row_bytes + pad`. Slots are placed one after another from SBUF address 0: each slot starts at
the first multiple of 512 at or after the end of the previous slot. The schedule is legal only if
the last slot ends at or below 16 MiB. `wr2kit.lower` returns every slot's base address.

## 5. Refusal reasons

| Reason | When |
| --- | --- |
| `kernel-invalid` | the kernel is not a valid WR-2 kernel |
| `tile-not-allowed` | a tile key is missing, unknown, or has a value outside the table |
| `tile-not-dividing` | a tile size does not divide its dimension (conv: or `tile.k` and `C` do not divide one another) |
| `loop-order-invalid` | `loop_order` is not a permutation of the family's letters |
| `too-many-iterations` | more than 16,384 iterations |
| `sbuf-overflow` | the allocator does not fit, or a tile is too large |
| `psum-overflow` | the PSUM footprint exceeds 2 MiB |
| `ksplit-invalid` | `ksplit` exceeds the number of `k` tiles |
| `sync-invalid` | a splittable stream's rows do not divide by `sync`, or `sync > 1` on attention |
| `dma-map-invalid` | `dma.map` misses or adds a stream, or names a queue outside `dma.queues` |
| `value-out-of-domain` | any other value outside its domain, or an unknown key |
| `option-not-applicable` | `preload` true or `ksplit` other than 1 on a family it does not apply to |

## 6. Canonical form

Two jobs are the same job when the canonical JSON texts of their normalised kernel and schedule
are equal (`wr2kit.canonical_text`): keys sorted, defaults filled, the kernel's `name` left out.

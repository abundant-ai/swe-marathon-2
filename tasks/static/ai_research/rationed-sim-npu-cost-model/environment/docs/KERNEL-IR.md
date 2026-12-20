# WR-2 kernel IR

A kernel is one fused operation the compiler schedules as a unit. It is written as a JSON object.
`wr2kit.normalise_kernel` checks it and returns its canonical form.

## 1. Families

Every kernel has a `family` and the family's integer fields. A `name` (a string) may be added;
it changes nothing. Every tensor is bf16 (2 bytes per element) and row-major.

| Family | Fields | What it computes |
| --- | --- | --- |
| `gemm` | `M`, `N`, `K`, `epilogue` | `C[M,N] = epi(A[M,K] @ B[K,N])` |
| `attention` | `BH`, `Sq`, `Skv`, `D`, `causal` | per head: `O = softmax(Q K^T / sqrt(D)) V` |
| `conv` | `N`, `H`, `W`, `C`, `F`, `R`, `S`, `stride`, `epilogue` | 2-D convolution, NHWC input, "same" padding, as an implicit GEMM |
| `norm` | `rows`, `cols`, `kind`, `residual`, `epilogue` | layernorm or rmsnorm over each row, optional residual add before it, optional activations after |
| `layout` | `rows`, `cols` | `Y[cols,rows] = X[rows,cols]^T` |
| `gather` | `vocab`, `dim`, `bags`, `bag_size`, `trace` | `Y[b,:] = sum of bag_size table rows` per bag, for an embedding table `T[vocab,dim]` |

Rules:
- **gemm, conv epilogue:** a list of distinct ops from `bias`, `relu`, `gelu`, `silu`, `scale`,
  `residual` (conv: no `residual`), applied in order to each output element. `residual` adds a
  tensor `R[M,N]`.
- **attention:** `D` is 64, 128 or 256; `causal` is true or false; a causal block has `Sq == Skv`.
  The key cache is stored transposed, `K[BH][D][Skv]`; `Q`, `V` and `O` are `[BH][S][D]`.
- **conv:** `stride` is 1 or 2; the filter is square (`R == S`) of size 1, 3, 5 or 7. Output size
  `Ho = ceil(H / stride)`, `Wo = ceil(W / stride)`. As a GEMM: `M = N * Ho * Wo`, `N = F`,
  `K = R * S * C`. Input `A[N][H][W][C]`, weights `B[R*S*C][F]`, output `C[M][F]`.
- **norm:** `kind` is `layernorm` (scale and shift: a parameter tensor `G[2][cols]`) or `rmsnorm`
  (scale only: `G[1][cols]`). `residual` adds `R[rows,cols]` first. The epilogue holds distinct
  ops from `gelu`, `silu`, `relu`, `scale`.
- **gather:** `bag_size` is at most 256. Lookup `u` (counting from 0 over the bags in order, and
  over each bag's lookups in order) reads table row `lookup_row(u)`, defined below. The kernel's
  lookups are a recorded trace, identified by `trace`, and are fixed by it.

```
lookup_row(u):                       # all arithmetic modulo 2**64
    z = trace + 0x9E3779B97F4A7C15 * (u + 1)
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9
    z = (z ^ (z >> 27)) * 0x94D049BB133111EB
    z = z ^ (z >> 31)
    hot = max(1, vocab // 64)
    if (z >> 40) & 3 == 0: return (z & 0xFFFFFFFF) % hot
    return (z & 0xFFFFFFFF) % vocab
```

## 2. Tensors in HBM

The kernel's tensors are placed from address `0x10000000` in this order, each starting on a
2 MiB boundary (the next tensor starts at the first 2 MiB boundary after the previous one ends):

| Family | Order |
| --- | --- |
| gemm | `A`, `B`, `C`, then `R` if the epilogue has `residual` |
| conv | `A` (the input), `B` (weights), `C` |
| attention | `Q`, `K`, `V`, `O` |
| norm | `X`, `R` (if `residual`), `G`, `Y` |
| layout | `X`, `Y` |
| gather | `T`, `Y` |

## 3. Lowering

A schedule (SCHEDULE.md) picks tile sizes and the loop order. The kernel then runs as a loop nest
over tile indices (MANUAL.md section 2). Each loop has a letter; its extent is the dimension
divided by the tile size. `wr2kit.lower` returns the plan below; this section states it.

A stream moves one tile per transfer. For each stream:
- `rows`, `row_bytes`: the tile's shape in SBUF (pitch = `row_bytes + pad`);
- `run`, `nruns`, `hstride`: the tile in HBM is `nruns` runs of `run` bytes, run `i` at
  `tile address + i * hstride`;
- the tile address is the tensor base plus, for each loop the stream depends on, that loop's index
  times the coefficient given;
- **splittable** streams are cut into `sync` parts (MANUAL.md 2.1).

Streams are listed in **stream order**, which is also the SBUF allocation order.

### 3.1 gemm and conv

Loops `m` (extent `M / tm`), `n` (`N / tn`), `k` (`K / tk`); `k` is the reduction loop.

| Stream | Role | rows x row_bytes | run, nruns, hstride | Coefficients |
| --- | --- | --- | --- | --- |
| `A` (gemm) | load, splittable | `tm x 2tk` | `2tk`, `tm`, `2K` | `m: 2 tm K`, `k: 2 tk` |
| `A` (conv) | load, splittable | `tm x 2tk` | see below | see below |
| `B` | load | `tk x 2tn` | `2tn`, `tk`, `2N` | `k: 2 tk N`, `n: 2 tn` |
| `R` (gemm with `residual`) | load | `tm x 2tn` | `2tn`, `tm`, `2N` | `m: 2 tm N`, `n: 2 tn` |
| `C` | store | `tm x 2tn` | `2tn`, `tm`, `2N` | `m: 2 tm N`, `n: 2 tn` |

The conv input tile is read im2col-style at the input's pixel pitch `p = 2 * stride * C`:
- if `tk <= C`: `run = 2tk`, `nruns = tm`, `hstride = p`, coefficients `m: tm p`, `k: 2tk`;
- if `tk > C`: `run = 2C`, `nruns = tm * (tk / C)`, `hstride = p`, coefficients `m: tm p`,
  `k: (tk / C) * 2 W C`.

Work:
- PE phase 0: activation `A`, weights `B`, `m = tm`, `n = tn`, `k = tk`.
- Epilogue (reads PSUM, and `R` when present), on `e = tm * tn` elements: simple `e` (the cast to
  bf16) plus `e` for each of `bias`, `relu`, `scale`, `residual`; transcendental `e` for each of
  `gelu`, `silu`.

### 3.2 attention

Loops `b` (extent `BH`), `q` (`Sq / tq`), `k` (`Skv / tkv`); `k` is the reduction loop. With
`causal`, an iteration whose key tile starts after the query tile ends (`k * tkv > q * tq + tq - 1`)
is skipped, and the last walked `k` of a query tile completes its output.

| Stream | Role | rows x row_bytes | run, nruns, hstride | Coefficients |
| --- | --- | --- | --- | --- |
| `Q` | load | `tq x 2D` | `2D`, `tq`, `2D` | `b: 2 Sq D`, `q: 2 tq D` |
| `K` | load | `D x 2tkv` | `2tkv`, `D`, `2Skv` | `b: 2 D Skv`, `k: 2 tkv` |
| `V` | load | `tkv x 2D` | `2D`, `tkv`, `2D` | `b: 2 Skv D`, `k: 2 tkv D` |
| `P` | SBUF scratch (one slot) | `tq x 2tkv` | none | none |
| `O` | store | `tq x 2D` | `2D`, `tq`, `2D` | `b: 2 Sq D`, `q: 2 tq D` |

Work per walked iteration:
- PE phase 0: `S = Q K^T` into PSUM: activation `Q`, weights `K`, `m = tq`, `n = tkv`, `k = D`.
- VE (reads PSUM): simple `3 tq tkv`, fused multiply-add `tq D`, transcendental `tq tkv`,
  reductions over `2 tq` rows of `tkv` elements. It writes `P`.
- PE phase 1: `O += P V`: activation `P`, weights `V`, `m = tq`, `n = D`, `k = tkv`.
- Epilogue (reads PSUM), per output tile: simple `2 tq D`, transcendental `tq`.

### 3.3 norm

One loop `r` (extent `rows / tr`). No reduction loop: every iteration completes an output tile.

| Stream | Role | rows x row_bytes | run, nruns, hstride | Coefficients |
| --- | --- | --- | --- | --- |
| `X` | load, splittable | `tr x 2cols` | `2cols`, `tr`, `2cols` | `r: 2 tr cols` |
| `R` (if `residual`) | load, splittable | `tr x 2cols` | `2cols`, `tr`, `2cols` | `r: 2 tr cols` |
| `G` | load (once) | `g x 2cols` | `2cols`, `g`, `2cols` | none |
| `Y` | store | `tr x 2cols` | `2cols`, `tr`, `2cols` | `r: 2 tr cols` |

`g` is 2 for layernorm and 1 for rmsnorm. Epilogue (reads `X`), with `e = tr * cols`:
- layernorm: fused multiply-add `4e`, reductions over `2tr` rows of `cols`;
- rmsnorm: fused multiply-add `3e`, reductions over `tr` rows of `cols`;
- both: transcendental `tr` (the reciprocal square root) plus `e` per `gelu` or `silu`; simple `e`
  (the cast) plus `e` per `relu` or `scale`, plus `e` when `residual` is set.

### 3.4 layout

Loops `r` (extent `rows / tr`) and `c` (`cols / tc`); every iteration completes an output tile.

| Stream | Role | rows x row_bytes | run, nruns, hstride | Coefficients |
| --- | --- | --- | --- | --- |
| `X` | load, splittable | `tr x 2tc` | `2tc`, `tr`, `2cols` | `r: 2 tr cols`, `c: 2 tc` |
| `Y` | store | `tc x 2tr` | `2tr`, `tc`, `2rows` | `r: 2 tr`, `c: 2 tc rows` |

Epilogue (reads `X`): a transpose of `tr * ceil(2tc / 64)` source lines.

### 3.5 gather

One loop `b` (extent `bags / tb`); every iteration completes an output tile.

| Stream | Role | rows x row_bytes | runs | Coefficients |
| --- | --- | --- | --- | --- |
| `T` | load, splittable | `tb*bag_size x 2dim` | `tb*bag_size` runs of `2dim` bytes; run `j` of tile `i` is table row `lookup_row(i * tb * bag_size + j)` at `T + row * 2dim` | tile `i` is the `b` index |
| `Y` | store | `tb x 2dim` | `2dim`, `tb`, `2dim` | `b: 2 tb dim` |

Epilogue (reads `T`): simple `tb * (bag_size - 1) * dim + tb * dim`.

## 4. Reload rule

A load stream fetches its tile again whenever one of the loop indices it depends on differs from
the previous walked iteration (MANUAL.md 2.1). Loop order therefore sets how often each operand
is fetched. `wr2kit.traffic(plan)` counts the bytes each stream moves under this rule.

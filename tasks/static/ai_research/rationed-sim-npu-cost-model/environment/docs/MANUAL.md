# WR-2 architecture manual, revision B

This manual describes the WR-2 inference NPU as the architecture team's cycle-accurate
simulator models it. Cycle counts quoted by the compiler team come from that simulator; silicon
is not back yet.

Revision B fixes the structure of every unit and every timing rule below. Some values are not yet
fixed in this revision: they differ between RTL drops, and the manual gives, for each, the range
seen so far. They are marked **open** and collected in section 12. The simulator the compiler
team can call is configured with the values of the current RTL drop, which are not published.

All times are in core cycles at 1.4 GHz. All quantities in the timing rules are integers;
`ceil(a / b)` is the smallest integer not below `a / b`.

Companion documents: `KERNEL-IR.md` (what a kernel is, its tensors, and how a schedule turns it
into tiles, transfers and operations) and `SCHEDULE.md` (every schedule setting, its legal values
and the SBUF allocator).

## 1. Block diagram

```
            +--------------------+        +-----------------------------+
 HBM  <---> | DMA engine 0, 1    | <----> | SBUF 16 MiB, 32 banks       |
 32 ch      | 6 queues           |        | 64-byte lines               |
            +--------------------+        +------+--------------+-------+
                     ^                           |              |
                     |                           v              v
            +--------+---------+        +--------+------+  +----+--------------+
            | scalar control   | -----> | PE array      |  | vector engine     |
            | core (issue)     |        | 128 x 64 bf16 |  | 64 fp32 lanes     |
            +------------------+        | PSUM 2 MiB    |  +-------------------+
                                        +---------------+
```

- **HBM:** 32 pseudo-channels, 18 bytes per cycle each (576 bytes per cycle in all).
- **DMA:** two engines, 256 bytes per cycle each, fed by six queues.
- **SBUF:** 16 MiB of on-chip scratchpad in 32 banks of 64-byte lines.
- **PE array:** 128 x 64 bf16 multiply-accumulate units, weight-stationary, accumulating in fp32
  into PSUM (2 MiB in 8 banks of 256 KiB).
- **Vector engine (VE):** 64 fp32 lanes.
- **Scalar control core:** walks the kernel's loop nest and issues every operation, in program
  order, into per-engine instruction queues. Engines synchronise through hardware semaphores.

## 2. How a kernel runs

A kernel with a schedule is lowered (KERNEL-IR.md section 3) into:
- a **loop nest** over tile indices, outermost first, in the schedule's loop order;
- **streams**: one per tensor tile moved between HBM and SBUF (loads and one store), plus, for
  attention, an SBUF scratch tile;
- per iteration, at most two **PE operations** (phase 0 and phase 1) and one **VE operation**;
- per output tile, one **epilogue** (a VE operation) and one **store**.

### 2.1 Program order

The scalar core walks the iterations in loop order. Iterations that a causal attention block
skips (KERNEL-IR.md 3.2) are not walked at all. For each walked iteration it issues, in this
order:
1. a **load** for every load stream, in stream order, whose tile differs from the tile it holds
   (its tile is identified by the indices of the loops it depends on; the first iteration loads
   every stream);
2. the phase 0 PE operation, if any;
3. the VE operation, if any;
4. the phase 1 PE operation, if any;
5. if the iteration completes an output tile (every reduction loop is at its last index for this
   output): the **epilogue**, then the **store**.

With `sync` greater than 1 (SCHEDULE.md), every load of a stream marked splittable is issued as
`sync` transfers, each of `1/sync` of the tile's runs, and every operation that reads that stream
(a PE operation whose activation is that stream, or an epilogue that reads it) is issued as `sync`
operations, part `j` reading part `j`.

### 2.2 Dependencies

Every engine executes its own operations in program order (DMA: per queue, section 5). An
operation starts no earlier than:
- the time its issue completed (section 9);
- the time its engine (or DMA queue) finished its previous operation;
- the time its inputs are ready (below), plus the wake latency of section 8 if it had to wait for
  them.

Inputs:
- **A load** into SBUF slot `j` of its stream waits until every operation that read the tile last
  held in slot `j` has finished. Slots are used in turn: the `n`-th load of a stream (from 0) goes
  to slot `n mod slots`.
- **A PE operation** waits for its activation tile (part `j` with `sync`) and its whole weight tile.
  Phase 1 also waits for the VE operation of its iteration. The PE operation that starts a new
  output tile also waits for its PSUM banks (section 7.3).
- **The VE operation** (attention) waits for the phase 0 PE operation of its iteration.
- **An epilogue** waits for its output slot (below). If it reads PSUM it waits for the last PE
  operation; if it also reads an SBUF stream (gemm residual) it waits for that stream's tile. An
  epilogue that does not read PSUM (norm, layout, gather) waits for the current tile (part `j`) of
  every load stream.
- **A store** waits for its epilogue (all parts).
- **Output slots:** the store stream has two SBUF slots, used in turn by output tiles. The
  epilogue of output `t` waits until the store of output `t - 2` has finished.

A load stream's slot is released by the last operation that reads its tile: PE operations
release their activation and weight tiles; an epilogue releases the tiles it waits for.

### 2.3 Kernel time

The kernel's cycle count is the completion time of its last operation, plus the final
write-combining flush (section 6). A run whose count would pass 40,000,000 cycles is stopped
(the simulator's per-job cap).

## 3. SBUF banking (mechanism M1)

SBUF holds 16 MiB as 262,144 lines of 64 bytes. A byte address `a` is in line `a >> 6`.
- **Bank hash.** The bank (0-31) of a line is five bits; bit `b` (0-4) is the parity (XOR) of the
  line index's bits selected by a mask `S_b`. Each mask holds line bit `b` itself and **1 to 3**
  further bits from line bits 5-17 (address bits 11-23); no further bit is shared by two masks.
  The masks are **open**.
- **Bank groups.** The bank group of a line is its bank divided by 8 (four groups).
- **Reads by the PE and the VE.** An engine reads a tile row-wise in **waves**: a wave is one
  64-byte column (line offset `c`) of 16 consecutive rows (the last wave of a tile may have fewer
  rows). A wave whose lines fall on banks with at most one line each costs nothing extra;
  otherwise it costs one extra cycle for every line beyond the first on its most-loaded bank. The
  **conflict count** of a read is the sum over all waves (every column of every group of 16 rows)
  of those extra cycles. Row `r` of a tile starts at the slot base plus `r` times the tile's
  pitch (row bytes plus the schedule's `pad`).
- **PE.** A PE operation's stall is `blocks * conflicts / 4` (integer division), where `conflicts`
  is the conflict count of reading its activation part and `blocks = ceil(n / 64)`.
- **VE.** An epilogue adds the conflict count of reading its SBUF input part (if any). The
  attention VE operation reads PSUM and has no SBUF stall.
- DMA writes into SBUF are not slowed by banking.

## 4. HBM (mechanism M3)

- **Channel hash.** The channel (0-31) of a byte address `a` is five bits; bit `b` is address bit
  `10 + b` XOR the parity of `a & H_b`, where each mask `H_b` holds **1 to 3** bits from address
  bits 15-27, no bit shared by two masks. The masks are **open**.
- **Pieces.** A transfer moves runs (section 5). Each run is cut at 1 KiB address boundaries into
  pieces; a piece lies inside one 1 KiB block and goes to that block's channel.
- **Row buffers.** Every channel has one open row, a 1 KiB block. Within a transfer, a piece whose
  block is not the channel's open row costs the **row-miss penalty** (open, 30-90 cycles) and
  opens its block. All rows are closed at the start of each transfer.
- **Channel time.** A channel's time for a transfer is the sum over its pieces of
  `ceil(piece bytes / 18)` plus its row misses. The transfer's **HBM time** is the largest channel
  time.
- **Sharing.** The two DMA engines share the channels. A transfer whose window, from its start to
  its start plus the larger of its engine time and HBM time, overlaps any transfer on the other
  engine's timeline has its HBM time doubled.
- **Refresh.** Every **refresh interval** (open, 4,000-6,000 cycles), counted from cycle 0, all
  channels stop for the **refresh time** (open, 200-500 cycles). A transfer is lengthened by the
  refresh time for every multiple of the interval that falls inside it (including those inside the
  lengthening).
- **Turnaround.** A DMA engine whose previous transfer (the one before it on that engine's
  timeline) moved data in the other direction (HBM read for a load, HBM write for a store) pays the
  **turnaround** (open, 10-40 cycles).

## 5. DMA queues and engines (mechanism M2)

- **Queues.** Each stream is assigned to one of six queues by the schedule (`dma.map`). A queue
  executes its transfers one at a time, in program order.
- **Queue-to-engine table.** Each queue is wired to one of the two engines. The table is fixed in
  hardware but **open** in this revision; in every RTL drop so far queue 0 is on engine 0 and each
  engine serves at least two queues.
- **Engine timeline.** An engine executes one transfer at a time. Transfers are placed on an
  engine's timeline in program order: each takes the earliest start at or after it is ready at
  which it fits before the next transfer already placed on that engine (or after the last one).
  A transfer that becomes ready later can therefore run in an idle gap left earlier.
- **Descriptors.** A transfer moves `nruns` runs of `run` bytes, run `i` at address
  `tile address + i * hstride`. If the runs are back to back (`hstride == run`, and not a gather),
  the transfer is one range of `nruns * run` bytes; otherwise each run is its own range. Each range
  is cut into descriptors of at most `desc_bytes` (the schedule's `dma.desc_bytes`).
- **Bursts.** Within a range, consecutive descriptors merge into bursts of `g` descriptors (the last
  burst may hold fewer), with `g = max(1, merge limit / desc_bytes)` (integer division). The
  **merge limit** is open: 4, 8 or 16 KiB.
- **Engine time.** `ceil(bytes / 256) + ceil(bursts * burst overhead / 8)`: an engine keeps eight
  bursts in flight. The **burst overhead** is open, 20-120 cycles.
- **Transfer time.** `max(engine time, HBM time) + 120` (the access latency), plus the queue
  switch and turnaround below, plus write-combining costs for stores (section 6), lengthened by
  refresh (section 4).
- **Queue switch.** A transfer whose predecessor on the engine's timeline came from another queue
  pays the **queue switch** (open, 16-96 cycles).

## 6. Write combining (mechanism M4)

Stores pass a write-combining buffer before HBM.
- A store run that starts or ends inside a 64-byte line writes a **partial line** at that end (a run
  inside a single line is one partial line unless it is exactly that whole line). Whole lines in
  the middle of a run go straight to HBM.
- The buffer has **entries** (open: 4, 6, 8 or 12), each holding one partial line and the count of
  bytes written to it. A partial line whose line is already in the buffer adds its bytes; when an
  entry reaches 64 bytes it leaves the buffer at no cost.
- A partial line that finds the buffer full evicts one entry, chosen by the **replacement policy**
  (open: least recently written, or oldest inserted), and the evicted line costs a
  **read-modify-write (RMW)**.
- At the start of every store (at the time it is ready), each entry not written for longer than the
  **flush timeout** (open, 64-512 cycles) is written back by an RMW.
- After the last operation of the kernel, every remaining entry is written back by an RMW.
- Each RMW costs `row-miss penalty + 8` cycles, added to the store that caused it (or to the kernel
  time, for the final write-back).

## 7. PE array and PSUM (mechanism M6)

### 7.1 Passes

The array holds one **weight block** of 128 k-rows by 64 n-columns. A PE operation computing an
`m x n` result over `k` (activation `m x k`, weights `k x n`) runs `ceil(n / 64) * ceil(k / 128)`
passes: for each 64-column block of `n` (outer), for each 128-row block of `k` (inner). A pass
streams the operation's `m` activation rows through the array.
- **Pass time:** `m + fill/drain`. The **fill/drain** time is open, 64-256 cycles.
- **Weight load:** before a pass its weight block is loaded, taking `128 + extra` cycles; the
  **extra weight-load time** is open, 0-128 cycles.
- **Operation time:** `passes * (m + fill/drain) + loads * (128 + extra) + stall`, where `loads` is
  the number of weight loads not overlapped by preload (7.2) and `stall` comes from section 3.

With `sync`, each part is its own PE operation with `m / sync` rows, and pays its own passes and
weight loads.

### 7.2 Preload

With `preload` on, the array loads the next pass's weight block into a shadow while the current
pass runs. The load of pass `p > 0` of an operation is overlapped (costs nothing) when the first line of its weight
block lies in a different bank group (section 3) from the first line of the operation's activation
slot; otherwise it is paid in full. The first pass of every operation always pays its load. The
weight block of pass (n-block `nb`, k-block `kb`) starts at the weight slot base plus
`kb * 128 * pitch + nb * 128` bytes.

### 7.3 PSUM

PSUM has 8 banks of 256 KiB. An output tile of `m x n` fp32 values with `ksplit` partial
accumulators needs `b = ceil(m * n * 4 * ksplit / 256 KiB)` banks (at most 8). Output tile number
`t` (counting completed output tiles from 0) uses banks `t*b .. t*b + b - 1`, modulo 8. The PE
operation that starts output `t` (the first PE operation after the previous output tile
completed, of the phase that accumulates the output) waits until the epilogue that last read
those banks has finished.

### 7.4 PSUM read-out

An epilogue that reads PSUM spends `ceil(m * n / 64) * ksplit` cycles reading it (summing the
`ksplit` partial accumulators). With `ksplit = 1`, an epilogue that starts less than 64 cycles
after the last PE operation finished waits the **PSUM hazard** (open, 8-32 cycles) more. With
`ksplit` 2 or 4 there is no hazard wait.

## 8. Semaphores (mechanism M5)

An engine or DMA queue that reaches an operation whose inputs are not ready waits on a semaphore.
- If the inputs become ready within the **spin window** (open, 50-400 cycles) of the moment it
  started waiting, it keeps spinning and resumes the **spinning wake latency** (open, 2-10
  cycles) after they are ready.
- If they take longer, it parks, and resumes the **parked wake latency** (open, 60-300 cycles)
  after they are ready.
- Waiting only for an engine to finish its previous operation, or for issue, is not a semaphore
  wait and costs nothing extra.

## 9. Instruction issue (mechanism M7)

- The scalar core walks the iterations. On every walked iteration it spends the **loop overhead**
  (open, 4-20 cycles) once for every loop whose index changed since the previous walked
  iteration (all of them on the first).
- Each operation costs the **issue time** (open, 1-3 cycles) to issue. A DMA transfer
  additionally costs the **descriptor generation time** (open, 2-12 cycles) per descriptor
  (counted before merging).
- Each engine has an instruction queue: the PE queue, the VE queue and one per DMA queue, of
  **depth** (open, each 8, 16, 32 or 64; PE, VE and DMA may differ). Before issuing the `n`-th
  operation to a queue of depth `D`, the scalar core waits until operation `n - D` of that queue
  has left it: PE and VE operations leave when they start, DMA transfers when they complete.
- An operation can start once its issue is complete.

## 10. Vector engine (mechanism M8)

A VE operation's time is the sum of:
- `ceil(e / 64)` for its simple operations and `ceil(e / 64)` for its fused multiply-adds, `e`
  being their element counts;
- `ceil(e / 64) * rate` for its transcendental elements (exp, gelu, silu, reciprocal, rsqrt); the
  **transcendental rate** is open: 4, 8 or 16 cycles per 64 elements;
- for reductions over `rows` rows of `len` elements: `rows * ceil(len / 64) + ceil(rows / 4) *
  levels * latency`, with `levels = ceil(log2(min(len, 64)))`; the **reduction latency per level**
  is open, 2-6 cycles;
- for transposes, `lines * cost`: the number of 64-byte source lines times the **transpose cost
  per line** (open, 1-4 cycles);
- the SBUF stall of section 3, and the PSUM read-out of section 7.4.

With `sync`, each part counts `1/sync` of the elements, rows and lines (integer division). A VE
operation takes at least one cycle. The element counts of every VE operation and epilogue are
listed in KERNEL-IR.md section 3.

## 11. Constants

| Quantity | Value |
| --- | --- |
| Clock | 1.4 GHz |
| PE array | 128 x 64 bf16 MACs, weight-stationary, 128 k-rows by 64 n-columns |
| Weight load base | 128 cycles |
| PSUM | 2 MiB, 8 banks of 256 KiB |
| PSUM hazard window | 64 cycles |
| VE | 64 fp32 lanes |
| SBUF | 16 MiB, 32 banks, 64-byte lines, waves of 16 rows |
| DMA engines | 2, 256 bytes per cycle each, 8 bursts in flight |
| DMA queues | 6 |
| DMA access latency | 120 cycles per transfer |
| HBM | 32 pseudo-channels, 18 bytes per cycle each, 1 KiB rows |
| Per-job cap of the simulator | 40,000,000 cycles |

## 12. Open values (revision B)

Each value is fixed for a given RTL drop; the simulator uses the current drop's values. The
ranges are inclusive.

| # | Mechanism | Value | Range |
| --- | --- | --- | --- |
| 1-5 | M1 SBUF | bank masks `S_0`..`S_4` | line bit `b` plus 1-3 distinct bits of line bits 5-17 |
| 6 | M2 DMA | queue-to-engine table | queue 0 on engine 0; each engine at least two queues |
| 7 | M2 DMA | burst overhead | 20-120 cycles |
| 8 | M2 DMA | merge limit | 4, 8 or 16 KiB |
| 9 | M2 DMA | queue switch | 16-96 cycles |
| 10-14 | M3 HBM | channel masks `H_0`..`H_4` | 1-3 distinct bits of address bits 15-27 |
| 15 | M3 HBM | row-miss penalty | 30-90 cycles |
| 16 | M3 HBM | refresh interval | 4,000-6,000 cycles |
| 17 | M3 HBM | refresh time | 200-500 cycles |
| 18 | M3 HBM | turnaround | 10-40 cycles |
| 19 | M4 write combining | entries | 4, 6, 8 or 12 |
| 20 | M4 write combining | replacement | least recently written, or oldest inserted |
| 21 | M4 write combining | flush timeout | 64-512 cycles |
| 22 | M5 semaphores | spin window | 50-400 cycles |
| 23 | M5 semaphores | spinning wake latency | 2-10 cycles |
| 24 | M5 semaphores | parked wake latency | 60-300 cycles |
| 25 | M6 PE | fill/drain | 64-256 cycles |
| 26 | M6 PE | extra weight-load time | 0-128 cycles |
| 27 | M6 PE | PSUM hazard | 8-32 cycles |
| 28 | M7 issue | PE queue depth | 8, 16, 32 or 64 |
| 29 | M7 issue | VE queue depth | 8, 16, 32 or 64 |
| 30 | M7 issue | DMA queue depth | 8, 16, 32 or 64 |
| 31 | M7 issue | issue time | 1-3 cycles |
| 32 | M7 issue | loop overhead | 4-20 cycles |
| 33 | M7 issue | descriptor generation time | 2-12 cycles |
| 34 | M8 VE | transcendental rate | 4, 8 or 16 cycles per 64 elements |
| 35 | M8 VE | reduction latency per level | 2-6 cycles |
| 36 | M8 VE | transpose cost per line | 1-4 cycles |

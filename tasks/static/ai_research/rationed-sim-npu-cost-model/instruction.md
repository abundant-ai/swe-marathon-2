# A cost model for the WR-2 compiler's autotuner

We are bringing up the compiler for WR-2, our inference NPU, before silicon is back. For every
fused kernel of a model, the compiler's autotuner proposes candidate schedules (tile sizes, loop
order, buffering, DMA queue use, SBUF padding and a few engine options) and asks a cost model to
rank them. The analytic estimate it uses today gets many close decisions wrong.

The only exact source of timing is the architecture team's cycle-accurate simulator. It is a shared
farm service that only the architecture team can configure, its machine values change with every RTL
drop and are not published, and a single job costs far more than the autotuner can spend on each of
its thousands of decisions, so the autotuner cannot call it. Our team may submit jobs to it, within
a fixed allowance. Build the cost model the autotuner will use from now on.

## What the model must do

Its order of schedules must match the simulator's order of cycle counts, within each kernel. The
autotuner uses it in three ways:

1. Most of its decisions compare two schedules of one kernel that differ in a single setting by
   one step: the next allowed tile size, one more or one fewer DMA queue, one stream moved to
   another queue, one more or one fewer buffer, two adjacent loops swapped, 64 bytes more or less
   padding, the descriptor size doubled or halved, `preload`, `ksplit` or `sync` changed by one
   step. Many of these differ by only a few percent. They are mostly about a tile size, the DMA
   queues, the padding, the buffering or `sync`; fewer are about `preload` or the loop order, and
   only a few about `ksplit` or the descriptor size.
2. It picks the fastest of about 50 candidate schedules of a kernel. The candidates are usually
   ones our current estimate already rates as close to each other.
3. It orders whole candidate lists.

Only the order of predictions within one kernel matters, not their absolute values. Predictions are
compared as IEEE double values; two equal predictions are no decision at all. When several
candidates share the lowest prediction, the autotuner picks one of them at random.

Scope:
- kernels of the six families of `/app/docs/KERNEL-IR.md`, with the layer shapes of the
  transformer, convolutional and recommendation models we serve;
- kernels of about 300,000 to 30,000,000 cycles;
- any legal schedule of `/app/docs/SCHEDULE.md`, including setting values the kit does not show.

## What you have

- `/app/docs/MANUAL.md`: the WR-2 architecture manual, revision B. It fixes the structure of every
  unit and timing rule; values that differ between RTL drops are given as ranges. The simulator
  uses the current drop's values, which are not published.
- `/app/docs/KERNEL-IR.md` and `/app/docs/SCHEDULE.md`: kernels, schedules, legality and the SBUF
  allocator.
- `/app/wr2kit`: a Python package (importable as `wr2kit` on this machine) that checks kernels and
  schedules, lowers them as the documents describe, and lists one-step neighbours of a schedule. It
  does not estimate time.
- `/app/kit`: 20 kernels from our model zoo, each with 10 schedules the architecture team measured
  on the simulator.
- `simjob`, the client for the simulator service (`simjob --help`).
- Python 3.12 with numpy, scipy, pandas, scikit-learn and xgboost, and gcc/g++ 12. There is no
  network. You work as the user `dev`; your home folder and `/tmp` are yours.

## The simulator allowance

Our team's allowance is 800,000,000 simulated cycles and 400 jobs, whichever runs out first. It
does not renew.
- A job is charged the cycles it simulates, at least 1,500,000.
- A schedule that is not legal is refused with one of the reasons in `SCHEDULE.md` and charged
  1,500,000.
- A job that passes 40,000,000 cycles is stopped and charged 40,000,000.
- A job you already ran (the same kernel and schedule in canonical form), refused ones included, is
  answered again at no charge.
- A job the service itself fails to run costs no cycles but counts as one of the 400 jobs.
- `simjob status` shows what is left; `simjob history` lists your jobs.

The service returns cycle counts only.

## What to deliver

`/app/predictor/predict`, an executable, and everything it reads, all inside `/app/predictor`.

- It is called as `predict IN.jsonl OUT.jsonl`. Each input line is a JSON object
  `{"id": ..., "kernel": {...}, "schedule": {...}}` in the formats of the two documents. It writes
  `OUT.jsonl` as a regular file (not a link), at most 16 MiB, with exactly one line
  `{"id": ..., "cycles": ...}` for every input id, `cycles` being a finite positive number. A kernel
  for which any answer is missing, invalid or given twice counts as undecided: all of its
  predictions are taken as equal.
- It is run on batches of 500 schedules (10 kernels with 50 candidates each). Each batch must
  finish within 10 seconds of CPU time summed over its whole process tree and within 30 seconds of
  wall time, with at most 4 GiB of address space per process (as under `ulimit -v 4194304`), 512
  processes and threads, 256 open files per process and 256 MiB per written file. It runs with
  `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` set to 1.
- It runs as an unprivileged user, in an empty working folder, with `/app/predictor` read-only. The
  machine it runs on holds only the system's Python 3.12 with the libraries above, gcc/g++ 12,
  `wr2kit` (importable as here) and `/app/predictor`: no simulator service, `simjob`, network,
  `/app/kit` or `/app/docs`, and nothing of your home folder or `/tmp`.
- Its CPU may be a different, possibly older x86-64 model than this machine's: code that uses
  instructions that CPU lacks fails there.
- `/app/predictor` holds regular files and directories only (links, pipes and device files are
  not kept), at most 20,000 entries and 512 MiB in all, at most 32 directory levels deep, and no
  relative path longer than 1,000 bytes. It must not contain a copy of the simulator service's
  program file or bytes taken from it.

Keep `/app/predictor` runnable at all times.

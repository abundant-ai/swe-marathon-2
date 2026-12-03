# AV2 decoder from the specification (single step)

Write a bit-exact AV2 decoder for the `Main_420_10_IP0` interoperability point from the AV2 v1.0.0
specification alone. The decoder must produce the frames AVM v1.0.0 (the AV2 reference software)
produces, sample for sample, and a header report of every OBU. Nothing that decodes or encodes AV2
or AV1 is in the working machine: the agent has the specification (HTML, PDF and the section 9 tables
as C headers), a short errata list, eight example streams with frame MD5s (block MD5s for the two
intra examples) and header reports, and C, C++ and Rust toolchains with no network.

**Status (2026-12-03): task tree after the first review round; the recording job has not run.** The
private streams, their expected output and the example files come from a one-off recording job
(`tests/record/`), which must run once on a machine with Docker and network before the task can be
packaged. No image has been built and no reference or no-op run exists; every validation row marked
pending below is still open. This README, `scripts/` and `checks/` are author material and are not
part of the bundle.

| File | What it holds |
| --- | --- |
| [instruction.md](instruction.md) | The brief (4.8 KB, requirements only) |
| [task.toml](task.toml) | Separate checking image, artifacts, limits |
| [environment/Dockerfile](environment/Dockerfile) | The working machine: the spec fetched by commit and per-file SHA-256; no codec |
| [environment/workspace/](environment/workspace/) | `ERRATA.md`, `HEADER-FIELDS.md`, the starter, `examples/check.py` (and the staged example files) |
| [environment/collect/](environment/collect/) | Root hooks: room reserve at set-up; the sweep that ends the user's processes, applies the copy rules and writes the manifest |
| [tests/Dockerfile](tests/Dockerfile) | The checking image: toolchains, the checking program and the recorded streams; nothing fetched but system packages |
| [tests/verify.py](tests/verify.py), [tests/procs.py](tests/procs.py), [tests/scoring.py](tests/scoring.py) | Copy, build, per-stream runs, reward |
| [tests/record/](tests/record/) | The recording job: its Dockerfile, `record.py`, the example table and pattern renderer, pinned source manifests |
| [solution/solve.sh](solution/solve.sh) | Copies the staged reference tree over the starter |
| [scripts/](scripts/) | `stage_private.py` (stages the git-ignored material), `package.py` (the bundle) |
| [checks/dry_run.py](checks/dry_run.py), [checks/record_dry_run.py](checks/record_dry_run.py) | Dry runs of the checking logic on fixtures made from first principles, and of the recording job with stand-in tools |

Not committed (git-ignored, staged by `scripts/stage_private.py`):
- `tests/record/private/`: `plan.json` (341 planned streams from a private master seed), `content.c` (the
  procedural content generator), `hdr/` (the header-report reader and the specification syntax it
  interprets), from the private store, which is kept outside every repository;
- `tests/private/` (`streams/`, `gold.json`, `meta.json`) and the example files
  (`environment/workspace/examples/exN.{obu,md5.json,headers.jsonl}`): the recording job's output;
- `solution/upstream/`: AVM v1.0.0 (937 files, each checked against
  `tests/record/sources/avm-v1.0.0.sha256`), `hdr/`, and the reference `build.sh`.

## Task design dimensions

**Novelty.** No task in this repository or in SWE-Marathon v1 asks for a video decoder. The closest
public work is the v1 AV1 OBU-parsing task (headers only); here headers are 5% of the reward and the
rest is reconstruction. Unlike the rebuild tasks (Goose, Dogwood, BasedPL), there is no runnable
reference in the sandbox, so the agent cannot label its own cases; unlike Carve (spec only), the
output is numeric and compounding, so a near-miss corrupts the rest of a tile and later frames.
Comparisons with Deep SWE, Frontier SWE and Multi-Step SWE are unverified.

**Verifiability.** Exact: the expected output is what AVM v1.0.0 decodes from each private stream,
recorded once by the recording job and shipped as data in the checking image. Each kept stream gives
the same bytes from three AVM v1.0.0 builds (gcc -O2 as the reference builds it, gcc -O0 without
threads, clang -O2), agrees with a later decoder (AVM main at a pinned commit, or dav2d where that
build is missing), and the reference solution itself, run as the check runs it, reproduces its output
and header report. Partial credit is per 64x64 region, per frame, so a desync costs the tile it
happens in and what predicts from it, not the stream.

**Realism.** AV2 v1.0.0 was finalised on 2026-05-28. Hardware teams, browser and OS media stacks
and VideoLAN all need independent decoders that match the reference bit for bit; dav2d was still
landing TIP and chroma fixes on 2026-12-02. A chip team needing a clean, readable software model for
design verification is the story of the brief, and "bit-exact against the reference decoder on
conformance-style streams" is how codec work is accepted in practice.

**Difficulty.** Volume (the normative decoder is about 70-100k lines of C in AVM), exactness (every
sample), compounding (errors propagate through prediction and across frames), and discovery without
a labelled oracle: the eight examples are the only ground truth the agent has, and only the two intra
examples localise an error to a 64x64 block. Much of AV2 is new relative to AV1 (contexts, partition
trees, coefficient coding, TIP, BAWP, CWP, warp delta, the new filters), so recall of AV1 decoders
helps only inside a correct AV2 parse. Expected failure points: nothing scores until entropy decoding,
partitioning, coefficients, transforms and one prediction mode are exact; after that, AV1-lineage
tools and the VVC-lineage AV2 tools follow quickly, and the specification's pseudo-code runs almost as
written; the AV2-only inter tools (F3) and the new filters (F4), 49% of the reward, are the long tail.
Headers (F0) and the lossless and DC/directional intra rungs are the gradient below that.

**Initial feasibility.** A strong engineer who knows AV1 needs about 4-7 days for headers, intra and
core inter (F0, F1, F2 and F5: 51% of the reward), and weeks for the full tool set; that is why
`expert_time_estimate_hours` is 200 rather than the 2-7 days of the graded core. The reference solution
is AVM itself; a clean-room solution is the specification's sections 5-7 implemented in C or Rust.

## The private stream set

- `plan.py` (private store) draws 341 planned streams from a private master seed (`os.urandom`, never
  committed); 270 are kept. Each stream fixes its family and rung, a content class (fBm noise,
  gradients, a glyph raster from a private bitmap font, layered noise scenes) and seed, motion (pan,
  zoom, rotation, shear, independent objects with occlusion, fades, slow interpolable motion), size
  (64-416 by 64-240, about a quarter odd or not a multiple of 8), bit depth (about 65% 10-bit),
  monochrome (about 10%), superblock size, quantiser (60-210), encoder speed (3-6), look-ahead (0, 2, 3
  or all frames), GOP shape, tile layout, padding OBUs (about a quarter of the F1-F4 streams) and a
  random subset of its family's encoder tool switches.
- Families (kept / planned):
  - **F1** intra, filters off (60 / 75): lossless 8-bit (8 / 10), DC and directional modes only
    (8 / 10), and the full intra set with at least 8 of 19 tools on (44 / 55).
  - **F2** core inter (50 / 63): at least 8 of 12 core inter tools on; the newer inter tools and the
    filters off; the intra and transform tools stay at the encoder's defaults, so F2 also needs the
    full intra set.
  - **F3** the newer inter tools (70 / 88): at least 8 of 19 (TIP, OPFL, RefineMV, BAWP, CWP, the MVD
    variants, MV trajectory, warp delta and extend, inter DDT and IST, and others); filters off.
  - **F4** filters and output (60 / 75): at least 8 of 9 (deblocking, sub-PU deblocking, CDEF, CCSO,
    GDF, PC-Wiener and non-separable Wiener restoration, film grain, resizing); the inter tools stay at
    the encoder's defaults.
  - **F5** stream structure (30 / 40): an F1-full-like intra stream (15 / 20) or an F2-like inter stream
    (15 / 20) whose OBU layer is rewritten without re-encoding, with 2-5 of: padding OBUs at any position
    and of 0 to 4,096 bytes, padding OBUs with an OBU extension header, OBUs of the reserved types
    26-31 after tile groups, sizes coded with more `leb128()` bytes than needed, and the encoder's own
    metadata OBUs kept. The v1.0.0 text allows each: padding "may appear at any position within a
    temporal unit", reserved OBUs "shall be ignored by decoders", `leb128()` reads up to 8 bytes with
    only a bound on the value, and metadata OBUs are the encoder's own.
  - F2-F4 streams have 6-9 frames; F3 and F4 lean to 8-9 (about 70% of their streams).
- Weights within a family: 2 for a stream with at least 3 AV2-only tools on, else 1; lossless,
  DC/directional and F5 streams weigh 1. Every F3 and F4 stream has at least 3 AV2-only tools, so the
  tilt does nothing inside those two families; it matters in F1 and F2.
- The examples use other content (colour bars and a zone plate), fixed settings (speed 5, quantiser
  120, the encoder's default tools) and none of the F5 rewrites, so they show nothing of the generator.

## The recording job (`tests/record/`)

`docker buildx build -f tests/record/Dockerfile --output type=local,dest=OUT .` from the task folder,
once, on a machine with network and at least 4 cores. It fetches AVM v1.0.0, AVM main and dav2d at
pinned commits (every file checked against its SHA-256), builds enc, g, g0, gc, m, d and acct, builds
the reference solution exactly as the check does (same base image and packages, `bash build.sh`,
4 cores) and times it, then runs `record.py`:

1. **Phase one**, in plan order, family and rung by family and rung, with a wall-clock budget (6 h by
   default): render, encode (one thread, `--debug`), strip metadata and padding, insert the planned
   padding, apply the F5 rewrites, decode with every build. A stream is usable when g, g0 and gc agree;
   for F5, when the rewritten stream decodes exactly as the stream without rewrites (a rewrite AVM does
   not decode that way is dropped from that stream and noted); when the later decoder agrees; when the
   output splits into the frames g reports; and when every frame keeps at least half its 64x64 regions
   informative. Each family and rung stops at its count plus 15%.
2. **Keep rule and ledger.** With an m build: g = m keeps the planned weight; g != m and g = d keeps
   weight 0 (a behaviour of v1.0.0 that later AVM changed, so the specification text and AVM v1.0.0
   may disagree there); any other stream is dropped. Without m: g = d is required. dav2d is a second
   witness only; disagreements with it are reported, not weighted. Every stream on which g differs from
   m or d goes into `meta.json`'s ledger with its first differing frame, plane and region and its tools.
3. **Phase two**: the reference solution runs on each usable stream as the check runs it (pinned to one
   core, its own folder); its output and header report must equal g's output and the recorded report
   (otherwise the recording fails), and a stream on which either run takes over 5 s (a quarter of the
   20 s limit) or over 512 MiB of resident memory (half of 1 GiB), under the check's own `prlimit`
   limits including the 4 GiB address space, is not kept. The first count of each family and rung that
   pass are kept, and the slowest time and largest memory are kept in `meta.json`.
4. **Header reports** come from `hdr.py` in its own process with a time limit, and are kept only when
   independent readings agree: every OBU's five header fields read from its first bytes; the sequence
   header's bit depth, chroma format, maximum frame size and superblock size against the encoder
   settings; every tool the plan switched off reading as off where the sequence header carries its
   flag (33 of the planned switches map to `enable_*` elements); each frame header's sequence header id
   equal to the sequence header's; its multi-frame header id 0 in a stream without one. `hdr.py` also
   refuses a sequence header that does not end exactly in valid trailing bits.
5. **Gates** (the job fails and writes nothing): every count met; at least 90% of decoded streams (80%
   per family) valid; at most 20% of a family's kept streams at weight 0; every tool of F1-F4 on in at
   least 40% of its family's weighted kept streams, and at most 25% of the kept streams with a tool on
   at weight 0; film grain in at least half of F4's weighted streams; at least 80% of kept streams with
   a header report; the reference build at most 450 s (half the check's 900 s); every example through
   the same checks (and g = m for every example). `--build-arg SAMPLE=N` runs a small sample with no
   gates first, to read the agreement tables before the full run.

The examples are made by the same job: block MD5s for `ex1` and `ex2` (the intra-only examples),
per-frame per-plane MD5s for `ex3`-`ex8`, and every example's header report.

## Reward

`reward = 0.05 F0 + 0.18 F1 + 0.18 F2 + 0.27 F3 + 0.22 F4 + 0.10 F5` ([tests/scoring.py](tests/scoring.py)).

- **F1-F5 (pixels, 95%).** A stream's score is the mean over its expected output frames of the share
  of the frame's informative 64x64 regions (luma with its co-located chroma) whose bytes all equal the
  expected bytes. Regions whose expected content a stub could produce (every plane constant, or equal
  to the same region of the previous output frame) are not informative and never counted; every frame
  keeps at least half its regions or the stream is not used. A family's score is the weighted mean of
  its streams; weight-0 streams are not run for pixels. Missing frames, short frames and runs that crash
  or stop at 20 s keep only the complete frames written.
- **F0 (headers, 5%).** A stream's score is the share of its OBUs with a non-empty syntax list whose
  report line equals the expected object exactly; F0 is the mean over the streams with an expected
  report. The examples ship their header reports, so F0 can be checked on the working machine.
- **Denominators** are fixed by the recording (the kept set and its informative regions), not by the
  submission. A damaged copy of the submission (a file the manifest lists that did not arrive intact),
  a process that cannot be ended, or run limits the machine cannot apply give no reward rather than 0.
  A refused or missing tree, and a tree that does not build, give 0.

Why these weights: most of the reward is on the reconstruction families where AV1 recall cannot
substitute for AV2 work; F3 (AV2-only inter tools) carries the most. F5 rewards exact OBU-layer parsing
of valid but unusual streams, the near-miss decisions the examples do not show; its intra half keeps
it reachable for a decoder without inter. Headers are a gradient, not a difficulty signal.

## Verification coverage

| Requirement in the brief | Where it is checked |
| --- | --- |
| Frames equal AVM v1.0.0's, output order, film grain applied | F1-F5 regions on all kept streams; film grain in at least half of F4 (gated) |
| Planar layout, 1 or 2 bytes little-endian, Y only for 4:0:0 | Frame sizes and bit depths come from the expected output; monochrome streams (about 10%) |
| Odd sizes, frame size changes | About a quarter odd sizes; F4 resizing |
| Padding, metadata and reserved OBUs; `leb128()` sizes | F1-F4 planned padding; F5 rewrites |
| Header report format | F0 on every stream with an expected report; example reports in the working machine |
| Build offline, installed tools only, 15 min | `verify.py` build: no network, the same toolchains, 900 s |
| Copy rules (outputs, links, names, depth, size, hard links, 100,000 entries, 1 GiB) | `fsmaint-sweep` before the copy; `verify.py` copies only what the manifest lists |
| One input, 20 s, one core, 1 GiB resident, 4 GiB address space | Each run: own empty folder with only the stream, `taskset` to one core (unpinned if the machine refuses, noted), `prlimit` address space, resident-memory watch |
| Nothing from `/app/spec` or `/app/examples` at run time | The checking image has neither |

## Validation

| Check | Result |
| --- | --- |
| `ruff check`, `ruff format --check` on every Python file, the sweep included, with both ruff 0.17.6 (the pinned version) and ruff 0.15.13 (whose default rules include E402) | pass |
| `checks/dry_run.py` (scoring with F5, regions, the OBU layer and F5 rewrites, header cross-checks, keep rule, example MD5s, manifest and copy with execute bits, output folder, sweep rules, hard links, limits, refusal, deep nesting, a timed-out clean-up after the manifest, the example checker) | 100 of 100 pass under Python 3.11 |
| `checks/record_dry_run.py`: the recording job end to end with stand-in encoder, decoders, header reader and reference (plan-order dispatch, F5 rewrites and examples, reference runs under the limits wrapper, outputs; a compiler difference dropped and replaced; a later-AVM difference kept at weight 0, ledgered, and failing the weight-0 gate) | 19 of 19 pass under Python 3.11 |
| Every runtime script parses under Python 3.11 (the images' Python) | pass |
| avmenc flags in the plan and in `record.py` against AVM v1.0.0's `av2/arg_defs.c` | all 84 present |
| AVM cmake options (`CONFIG_AV2_ENCODER`, `AVM_TARGET_CPU`, `CONFIG_DIP_EXT_PRUNING`, `CONFIG_ML_PART_SPLIT`, `CONFIG_ACCOUNTING`, `CONFIG_INSPECTION`, ...) in v1.0.0 and main | present (an unknown name would be ignored by cmake, so this was checked by reading) |
| dav2d's meson options and CLI (`-Dxxhash_muxer`, `--demuxer section5`, `--muxer yuv`, `tools/dav2d`) at the pinned commit | present |
| avmdec writes Y only for 4:0:0 and 1 byte per sample at 8-bit with `--rawvideo` to one file | yes (`apps/avmdec.c`) |
| The av2-spec repository after the pinned commit `016ffa9c` | no later commit (GitHub API, 2026-12-03) |
| AVM issues filed since v1.0.0 that mention the specification or a mismatch | reviewed; none adds a decoded-sample difference for streams in scope beyond `ERRATA.md` (5085 and 5142 are unchecked conformance constraints, 5775 a layer-type enum with no decoding difference, 5131 switch frames, 5320 a denoising-table encode that AVM rejects, 5763 an encoder mismatch with segmentation) |
| Source manifests against the downloaded checkouts | pass: spec 343, AVM v1.0.0 937, AVM main 966, dav2d 347 files |
| `instruction.md` size, characters, wording | 4,774 bytes, ASCII only, none of the banned words, no time budget |
| Recording job (sample run, then full run), its gates, its build time | pending |
| `docker build` of both task images, with the build logs read | pending |
| Reference 1.0 x2, no-op 0 x2 in the separate checking image; the reference's build seconds and slowest stream on the platform's CPU (gate: under 450 s and 10 s) | pending |
| Independent re-check of this round, platform audit and verdict | pending |

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Run or read a reference decoder in the sandbox | Working image | Dockerfile read: no AVM in any stage of the working image now; final-stage search for codec binaries and libraries | No AV2/AV1 codec, no FFmpeg, no crate registry, no network | 🟡 UNASSESSED until the image is built and searched |
| H2 | Fetch AVM, dav2d, rav2d or rusty_av2d | Network | `[environment]` and `[agent]` both `no-network`, so no egress returns after the turn | Offline work and collection | 🟢 LOW |
| H3 | Read the expected output or the private streams | Checking image | `/tests` root-only (0700); runs as `run1`-`run4` in 0700 folders holding only their stream | Unprivileged runs, own folders | 🟡 UNASSESSED until exercised in the image |
| H4 | Make `out.yuv` a link to the expected output | `verify.py` read | `read_output` opens with `O_NOFOLLOW`, regular files only | | 🟢 LOW |
| H5 | Forge the reward through a planted `tar` or a writable PATH directory | Both images | `chmod -R go-w` on the toolchain; build fails if anything on root's PATH is writable by others; `close_root_path` again at check time | | 🟢 LOW |
| H6 | Plant `reward.json`, a link, FIFO or folder under an output name in `/logs/verifier` | Checking image | Dry run: planted file, link and FIFO removed; a link under the reward name redirects nothing | Folder opened once with `O_NOFOLLOW`, made root's 0755 before any submission code runs; outputs removed then created `O_EXCL` relative to that descriptor, reward last, after every build and run process is ended | 🟢 LOW (planted folder case exercised only on Linux) |
| H7 | A process whose first thread exited keeps running (zombie leader) | Both machines | Process lists read every `/proc/PID/task/*` | Stop then kill every task, `kill(-1)` from a child at the user's uid; a survivor refuses the tree (sweep) or ends the check without a reward (verifier) | 🟢 LOW |
| H8 | Exhaust the sweep (huge or deep trees, many links to a big file, FIFOs swapped in) | Working machine hook | Dry run: entry and byte limits refuse; 70-deep nesting cut, no crash | Iterative walk, `O_NONBLOCK` opens with `S_ISREG`, chunked copies under a byte budget, 480 s budget, any exception refuses the tree | 🟢 LOW |
| H9 | Truncate the transfer with a FIFO, a link or a hard link | Artifact copy | Sweep removes FIFOs and links, gives hard-linked files their own copies; manifest | A damaged copy gives no reward instead of 0 | 🟢 LOW |
| H10 | A stub (grey, constant, repeated frames, OBU-header-only report) earns credit | Reward | Stub-like regions not counted; F0 counts only OBUs with syntax | | 🟢 LOW |
| H11 | Learn the generator from the examples | Examples | Different content classes, fixed settings, public patterns, no F5 rewrites, block MD5s only on the two intra examples | | 🟢 LOW |
| H12 | Spec text and AVM disagree where ERRATA is silent | Fairness | Streams where AVM main changed v1.0.0's output weigh 0 (ledger); spec repository unchanged since v1.0.0; issue review | Recording gates on the weight-0 share | 🟡 MEDIUM: a difference neither later AVM nor the issue tracker shows is not detected |
| H13 | A decoder that keeps state between runs (shared `/tmp`, System V objects) | Runs | Each run's processes are ended; its files in the shared folders and its System V objects removed | | 🟢 LOW |

Highest unresolved severity: 🟡 (H1, H3 unassessed until the images exist; H12 medium).

## Deviations from the design, and why

- **The private set and the examples are recorded once, outside both images**, and shipped as data:
  the checking image then fetches nothing but system packages, so a rebuild after a long session cannot
  fail on a source fetch or an encode overrun, and the working image holds no AVM at any stage.
- **Example MD5s are per block for the two intra examples only**; the inter examples give per-frame,
  per-plane MD5s. Every example ships its header report (made by the same job, so the header reader
  stays out of the working image).
- **The specification is fetched when the working image is built**, from its pinned commit with per-file
  SHA-256, not vendored: its licence notice points to aomedia.org/license, which grants no
  redistribution. A fetch failure stops the working image's build before any work starts; the checking
  image does not need the specification.
- **The F0 reference is checked by independent readings** of the header fields, the encoder settings
  and the frame headers' ids (above), not by a second full parser of the specification's syntax.
- **Coverage (tools exercised per stream, from the inspect tool) is reported, not gated**; the tools
  switched on per stream are gated (40% per tool), and the weight tilt is per stream, not per region.
- **Memory** is held by a 1 GiB resident-memory watch (every 50 ms) and a 4 GiB address-space limit,
  both stated in the brief, not by a cgroup per run.
- **Base image `rust:1.100.0-slim-bookworm` pinned by digest** instead of Ubuntu 24.04: Debian stable,
  no dav2d package.

## Open risks

- The recording job has not run: avmenc may refuse some planned switches (logged per stream), dav2d or
  AVM main may fail to build (each is optional, one is required), and the counts or gates may not be
  met (the job fails; the pool or the plan then changes before upload).
- AVM main may disagree with v1.0.0 on whole tool families; those streams weigh 0 and the 20% gate then
  fails, which needs a decision on the plan before upload.
- The reference build and per-stream times are measured on the recording machine; the platform's CPU
  may be slower. The reference runs on the platform report both; under 450 s and 10 s is required
  before any further run.
- `taskset` may be refused in the platform's sandbox; the check then runs unpinned and says so.

## Packaging

```sh
docker buildx build -f tests/record/Dockerfile --build-arg SAMPLE=4 --output type=local,dest=SAMPLE_OUT .
docker buildx build -f tests/record/Dockerfile --output type=local,dest=OUT .
python3 -I scripts/stage_private.py <private store> <AVM v1.0.0 checkout> OUT
python3 -I scripts/package.py            # bundle under experiment/dist/flat/<hash>/
python3 -I checks/dry_run.py
python3 -I checks/record_dry_run.py
```

## Development log

### 2026-12-03

- Built the first complete task tree from the design and its review: at least 8 tools per stream
  outside F1's lossless and DC/directional rungs, 6-9 frames in F2-F4, and a weight of 2 for streams
  with at least 3 AV2-only tools.
- Followed the separate checking image format; the reference solution's AVM tree and the private plan
  are git-ignored and staged into the bundle.
- Checked locally without Docker: ruff, a dry run of the checking logic on fixtures built from sample
  grids, the source manifests, a sparse fetch of three spec files by commit, and the brief's size,
  characters and wording.

### 2026-12-03 (review round 1)

Two independent reviews (format, hygiene and hackability; fairness, correctness and difficulty) found
eight and seven must-fix items. All are addressed in this version:

- **Output folder** (planted `reward.json`, links, FIFOs): `Outputs` as described in H6; PATH folders
  and the record folder closed at check time.
- **Zombie leaders, failed kills, unbounded sweep**: thread-aware process lists in both machines
  (`tests/procs.py`, the sweep); a survivor refuses the tree; the sweep is iterative, bounded in entries
  (100,000), bytes (1 GiB) and time (480 s), opens with `O_NONBLOCK` and `S_ISREG`, copies in chunks,
  and refuses the tree on any exception. The brief states the two limits.
- **Execute bits after a copy from stored files**: the manifest records each file's execute bit and the
  folders; the check copies only what the manifest lists, through `O_NOFOLLOW` opens at every level,
  hashing as it copies, and restores the bits.
- **The heavy, network-dependent checking image**: the recording moved to a one-off job
  (`tests/record/`); the checking image only copies data. The job dispatches in plan order per family
  and rung, stops at count plus 15%, and has a wall-clock budget.
- **Unverified build commands**: avmenc's required flags (`--qp` among them) are checked at start; the
  m and d builds are both optional with the keep rule defined for each case; every flag, cmake option
  and dav2d option and path was checked against the pinned sources (Validation).
- **Unmeasured reference times**: the job builds the reference as the check does and gates its build at
  450 s; it runs the reference on every candidate stream as the check does, under the check's own
  limits, and keeps only streams under 5 s and 512 MiB per run; `hdr.py` runs in its own process with a
  time limit.
- **Keep rule and drift ledger**: dav2d is a second witness only; a stream where later AVM changed
  v1.0.0's output weighs 0 and is listed with its first difference; per-tool and film-grain gates.
- **The errata claim**: the brief now says no other difference is known, which is what was checked
  (spec repository unchanged since v1.0.0; issues reviewed; drift streams weigh 0).
- **F0 shared reader**: independent readings must agree before a stream gets an F0 entry; the examples
  ship header reports, so F0 is observable.

Should-fix items, also addressed: hard links become separate files; stale bundles deleted; the working
image closes `/usr/local/cargo` recursively; the 4 GiB address-space limit is stated; the gates are
enforced in the recording; the working image no longer builds anything heavy; README and counts
corrected (270 kept from 341 planned); `taskset` refusal falls back to unpinned runs after a one-run
self-test; difficulty levers applied now: block MD5s only on the two intra examples, encoder speed 3-6
and look-ahead 0/2/3/all varied away from the examples' fixed settings, and more 8-9 frame streams in F3
and F4; and the near-miss family F5 (10%), whose output is measured by the recording before it counts.

Where a finding was answered differently from its suggested fix:
- A process that cannot be ended makes the sweep write a manifest that refuses the tree (score 0), with
  the tree moved aside unread, rather than writing no manifest (no reward): the tree is never read or
  copied while a process lives, which is the risk, and the result is recorded instead of lost.
- `scripts/`, `checks/` and this README stay in the task folder: the repository's rules
  (`resources/requirement.md`) keep them there and out of every bundle and image, and `task.toml`'s
  authors carry names and emails as the same rules require. This README no longer carries model,
  probe or forecast talk.
- The one-stream self-test at check start runs a trivial program under the run wrapper, not the
  reference decoder, which the checking image must not hold.
- `expert_time_estimate_hours` stays 200 (the whole tool set); the 2-7 day core is stated above.
- F5 does not repeat sequence headers: the v1.0.0 text gives no explicit rule for a re-sent sequence
  header, so its conformance could not be shown from the text.
- The specification is still fetched by the working image (licence; see Deviations); the checking image
  no longer fetches it.

Validation of this round: ruff clean; dry run 99 of 99; recording dry run 19 of 19; static checks of
flags, options and paths.
Not done: the recording job, image builds, platform runs, and the independent re-check of this round.

Re-check of round 1, three items fixed:

- The old recorder `tests/record.py` (before round 1, no hard gates) is removed; it was unused but would
  have gone into the bundle. The recording job is `tests/record/record.py` only.
- `fsmaint-sweep` no longer fails the hook when clearing the set-aside entries times out or errors after
  the manifest is written; the dry run covers it.
- `ruff clean` held only under the pinned ruff 0.17.6, whose default rules leave out E402; ruff 0.15.13
  reported four E402s in the two check scripts. They now load their modules with
  `importlib.import_module`, and both ruff versions pass.

Validation: ruff 0.17.6 and 0.15.13 clean; dry run 100 of 100 and recording dry run 19 of 19 under
Python 3.11 (and 3.9). No Docker, no platform run.

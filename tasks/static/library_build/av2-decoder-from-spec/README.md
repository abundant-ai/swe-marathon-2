# AV2 decoder from the specification (single step)

Write a bit-exact AV2 decoder for the `Main_420_10_IP0` interoperability point from the AV2 v1.0.0
specification alone. The decoder must produce the frames AVM v1.0.0 (the AV2 reference software)
produces, sample for sample, and a header report of every OBU. Nothing that decodes or encodes AV2
or AV1 is in the working machine: the agent has the specification (HTML, PDF and the section 9 tables
as C headers), a short errata list, eight example streams with frame and 64x64-block MD5s, and C,
C++ and Rust toolchains with no network.

**Status (2026-12-03): first build of the task tree, nothing run.** No image has been built, no
reference or no-op run exists, and the blind probe registered for this design has not run. Every
validation row below is pending. The rest of this README and `checks/` are author notes; neither is
shipped.

| File | What it holds |
| --- | --- |
| [instruction.md](instruction.md) | The brief (4.5 KB, requirements only) |
| [task.toml](task.toml) | Separate checking image, artifacts, limits |
| [environment/Dockerfile](environment/Dockerfile) | The working machine: spec and AVM fetched by commit and per-file SHA-256; AVM only in a stage that records the 8 examples |
| [environment/examples-src/](environment/examples-src/) | The two public patterns (colour bars, zone plate) and the example recorder |
| [environment/workspace/](environment/workspace/) | `ERRATA.md`, `HEADER-FIELDS.md`, the starter, `examples/check.py` |
| [environment/collect/](environment/collect/) | Root hooks: room reserve at set-up; the sweep that applies the copy rules and writes the manifest |
| [tests/Dockerfile](tests/Dockerfile) | The checking image: builds enc, g, g0, acct, m and d, records the private set, keeps no codec |
| [tests/record.py](tests/record.py) | Makes the private streams and records the expected output (runs at image build) |
| [tests/verify.py](tests/verify.py), [tests/scoring.py](tests/scoring.py) | Build, per-stream runs, reward |
| [solution/solve.sh](solution/solve.sh) | Copies the staged reference tree over the starter |
| [scripts/](scripts/) | `stage_private.py` (stages the git-ignored material), `package.py` (the bundle) |
| [checks/dry_run.py](checks/dry_run.py) | Dry run of the checking logic on fixtures made from first principles |

Not committed (git-ignored, staged by `scripts/stage_private.py` from the private store, which is kept
outside every repository and backed up there):
- `tests/private/`: `plan.json` (301 planned streams from a private master seed), `content.c` (the
  procedural content generator), `hdr/` (the header-report reader and the specification syntax it
  interprets);
- `solution/upstream/`: AVM v1.0.0 (937 files, each checked against `environment/sources/avm-v1.0.0.sha256`),
  `hdr/`, and the reference `build.sh`.

## Task design dimensions

**Novelty.** No task in this repository or in SWE-Marathon v1 asks for a video decoder. The closest
public work is the v1 AV1 OBU-parsing task (headers only); here headers are 5% of the reward and the
rest is reconstruction. Unlike the rebuild tasks (Goose, Dogwood, BasedPL), there is no runnable
reference in the sandbox, so the agent cannot label its own cases; unlike Carve (spec only), the
output is numeric and compounding, so a near-miss corrupts the rest of a tile and later frames.
Comparisons with Deep SWE, Frontier SWE and Multi-Step SWE are unverified.

**Verifiability.** Exact: the expected output is what AVM v1.0.0 decodes from each private stream,
recorded inside the checking image's build. Each stream also passes a determinism check (an
unoptimised, single-threaded AVM build must agree byte for byte) and a cross-check against two other
decoders (AVM's later main branch and VideoLAN's dav2d); streams where AVM agrees with neither are
dropped, and streams where it disagrees with dav2d keep weight 0 (a disputed reading of the
specification must not cost the agent). Partial credit is per 64x64 region, per frame, so a desync
costs the tile it happens in and what predicts from it, not the stream.

**Realism.** AV2 v1.0.0 was finalised on 2026-05-28. Hardware teams, browser and OS media stacks
and VideoLAN all need independent decoders that match the reference bit for bit; dav2d was still
landing TIP and chroma fixes on 2026-12-02. A chip team needing a clean, readable software model for
design verification is the story of the brief, and "bit-exact against the reference decoder on
conformance-style streams" is how codec work is accepted in practice.

**Difficulty.** Volume (the normative decoder is about 70-100k lines of C in AVM), exactness (every
sample), compounding (errors propagate through prediction and across frames), and discovery without
a labelled oracle: the eight examples and their per-block MD5s are the only ground truth the agent
has. Much of AV2 is new relative to AV1 (contexts, partition trees, coefficient coding, TIP, BAWP,
CWP, warp delta, the new filters), so recall of AV1 decoders helps only inside a correct AV2 parse.

**Initial feasibility.** A strong engineer who knows AV1 needs about 4-7 days for headers, intra and
core inter, and weeks for the full tool set, which gives headroom. The reference solution is AVM
itself (it scores 1.0 by construction if the image builds as written); a clean-room solution is the
specification's sections 5-7 implemented in C or Rust.

## The private stream set (hidden-case generator)

- `plan.py` (private store) draws 301 streams from a private master seed (`os.urandom`, never
  committed). Each stream fixes its family and rung, a content class (fBm noise, gradients, a glyph
  raster from a private bitmap font, layered noise scenes) and seed, motion (pan, zoom, rotation,
  shear, independent objects with occlusion, fades, slow interpolable motion), size (64-416 by
  64-240, about 30% odd or not a multiple of 8), bit depth (about 60% 10-bit), monochrome (about 10%),
  superblock size, QP, GOP shape, tile layout, padding OBUs (about a quarter of the streams) and a
  random subset of its family's encoder tool switches.
- Families: **F1** intra (lossless 8-bit, DC/directional only, and the full intra set with at least 8
  of 19 tools on), **F2** core inter (at least 8 of 12 tools; the newer inter tools and the filters
  off), **F3** the newer inter tools (at least 8 of 19: TIP, OPFL, RefineMV, BAWP, CWP, the MVD
  variants, MV trajectory, warp delta and extend, inter DDT and IST, and others; filters off),
  **F4** filters and output (at least 8 of 9: deblocking, sub-PU deblocking, CDEF, CCSO, GDF,
  PC-Wiener and non-separable Wiener restoration, film grain, resizing). F2-F4 streams have 6-9
  frames.
- `record.py` renders, encodes (avmenc, `--debug`, one thread, plain C build, so the streams are the
  same on any machine), strips metadata and padding OBUs, inserts the planned padding OBUs, and
  decodes with every build. It keeps streams in plan order until each family and rung has its count:
  F1 60 (8 lossless, 8 DC/directional, 44 full), F2 50, F3 70, F4 60, 240 in all.
- The examples use other content (colour bars and a zone plate) and fixed encoder defaults, so they
  show nothing of the generator.

## Reward

`reward = 0.05 F0 + 0.20 F1 + 0.20 F2 + 0.30 F3 + 0.25 F4` ([tests/scoring.py](tests/scoring.py)).

- **F1-F4 (pixels, 95%).** A stream's score is the mean over its expected output frames of the share
  of the frame's informative 64x64 regions (luma with its co-located chroma) whose bytes all equal the
  expected bytes. Regions whose expected content a stub could produce (every plane constant, or equal
  to the same region of the previous output frame) are not informative and never counted; every frame
  keeps at least half its regions or the stream is not used. A family's score is the weighted mean of
  its streams: weight 2 for a stream with at least 3 AV2-only tools on, 1 otherwise, 0 for a stream
  where AVM and dav2d disagree. Missing frames, short frames and runs that crash or stop at 20 s keep
  only the complete frames written.
- **F0 (headers, 5%).** A stream's score is the share of its OBUs with a non-empty syntax list whose
  report line equals the expected object exactly; F0 is the mean over the streams with an expected
  report (the reader's output must agree with each stream's encoder settings on bit depth, chroma
  format, maximum frame size and superblock size, or the stream has no F0 entry).
- **Denominators** are fixed by the image build (the kept set and its informative regions), not by
  the submission. A damaged copy of the submission (a file the manifest lists that did not arrive
  intact) gives no reward rather than 0. A tree that does not build gives 0.

Why these weights: most of the reward is on the reconstruction families where AV1 recall cannot
substitute for AV2 work; F3 (AV2-only inter tools) carries the most. Headers are a gradient for
weaker models, not a difficulty signal.

## Verification coverage

| Requirement in the brief | Where it is checked |
| --- | --- |
| Frames equal AVM v1.0.0's, output order, film grain applied | F1-F4 regions on all kept streams; F4 streams carry film grain |
| Planar layout, 1 or 2 bytes little-endian, Y only for 4:0:0 | Frame sizes and bit depths come from the expected output; monochrome streams (~10%) |
| Odd sizes, frame size changes | ~30% odd sizes; F4 resizing |
| Padding OBUs | ~25% of the streams |
| Header report format | F0 on every stream with an expected report |
| Build offline, installed tools only, 15 min | `verify.py` build: no network, the same toolchains, 900 s |
| One input, 20 s, one core, 1 GiB | Each run: own empty folder with only the stream, `taskset` to one core, stopped at 20 s or 1 GiB resident |
| Build outputs and links discarded | `fsmaint-sweep` before the copy; `verify.py` again before the build |
| Nothing from `/app/spec` or `/app/examples` at run time | The checking image has neither |

## Validation

| Check | Result |
| --- | --- |
| `ruff check`, `ruff format --check` on the committed Python (ruff 0.17.6, the pinned version) | pass |
| `checks/dry_run.py` (scoring, region selection, copy check, source copy, sweep rules) | pass on this Mac |
| `fetch_pinned.sh` mechanics (sparse fetch by commit, per-file SHA-256) | pass on 3 small spec files; full sets not fetched locally |
| Source manifests against the downloaded checkouts | pass: spec 343, AVM v1.0.0 937, AVM main 966, dav2d 347 files |
| `instruction.md` size, characters, wording | 4,492 bytes, ASCII only, none of the banned words |
| `docker build` of either image | pending (no local Docker; the platform builds both) |
| Reference 1.0 x2, no-op 0 x2 in the separate checking image | pending |
| Record-stage gate (valid share, zero-weight share, counts) | pending: printed in the checking image's build log and kept in `/tests/private/meta.json` |
| Image build times (agent image with the 8 examples; checking image with ~300 encodes) | pending; the checking image's 7,200 s build limit is a guess |
| Platform pre-run audit and verdict | pending |
| 20+ independent QA passes, TASK_HYGIENE and TBS_VERIFIER_FORMAT review by an independent reviewer | pending |

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Run or read a reference decoder in the sandbox | Working image | Dockerfile read: AVM exists only in the `examples` build stage; final-stage canary for codec binaries and libraries | No AV2/AV1 codec, no FFmpeg, no crate registry, no network | 🟡 UNASSESSED until the image is built and searched |
| H2 | Fetch AVM, dav2d, rav2d or rusty_av2d | Network | `[environment]` and `[agent]` both `no-network`, so no egress returns after the turn | Offline work and collection | 🟢 LOW (same setting as an accepted task) |
| H3 | Read the expected output or the private streams | Checking image | `/tests` root-only (0700); runs as `run1`-`run4` in 0700 folders holding only their stream | Unprivileged runs, own folders | 🟡 UNASSESSED until exercised in the image |
| H4 | Make `out.yuv` a link to the expected output | `verify.py` read | `read_output` opens with `O_NOFOLLOW`, regular files only; `/tests` is unreachable anyway | | 🟢 LOW (dry run covers the link rule of the copy, not this read) |
| H5 | Forge the reward through a planted `tar` or a writable PATH directory | Both images | PATH gate copied from an accepted task | `chmod go-w` on the toolchain; build fails if anything on root's PATH is writable by others | 🟢 LOW |
| H6 | Truncate the transfer with a FIFO or an outward link | Artifact copy | Sweep removes them; manifest; dry run | A damaged copy gives no reward instead of 0 | 🟢 LOW |
| H7 | A stub (grey, constant, repeated frames, OBU-header-only report) earns credit | Reward | Stub-like regions not counted; F0 counts only OBUs with syntax | | 🟢 LOW for pixels; F0 credit needs real parsing |
| H8 | Learn the generator from the examples | Examples | Different content classes, encoder defaults, public patterns | | 🟢 LOW |
| H9 | Spec text and AVM disagree where ERRATA is silent | Fairness | Streams where AVM and dav2d disagree weigh 0 | Measured rates in `meta.json` | 🟡 MEDIUM: dav2d may share AVM's reading |
| H10 | A decoder that keeps state between runs (shared `/tmp`) | Runs | Each run's processes are ended; nothing useful crosses streams | | 🟢 LOW |

Highest unresolved severity: 🟡 (H1, H3 unassessed until the images exist; H9 medium).

## Expected scores (forecasts, not measurements)

- Frontier model, one 9.6 h session: about 0.25 (0.05-0.65, bimodal). Reconstruction is a cliff:
  nothing scores until entropy decoding, partitioning, coefficients, transforms and one prediction
  mode are exact; after that, AV1-lineage tools and the VVC-lineage AV2 tools follow fast, and the
  specification's pseudo-code runs almost as written. F3's AV2-only inter tools and F4's new filters,
  55% of the reward, are where the run ends.
- Mid-tier model: headers (up to 0.05) and possibly a few lossless or DC-only intra regions.

## Deviations from the design, and why

- **Examples ship MD5s per 64x64 block, not per tile, and no header report.** The block grid is at
  least as fine as the tiles of the example configurations and needs no tile parse. A header report
  for the examples would put the header reader (5% of the answer) into the working image's build
  context.
- **Base image `rust:1.100.0-slim-bookworm` pinned by digest** instead of Ubuntu 24.04: the same base
  as an accepted Rust task, Debian stable (no dav2d package).
- **The specification is fetched at image build** from its pinned commit with per-file SHA-256, not
  vendored: its licence grants no redistribution, and a fetch failure stops the working image's build
  before any work starts.
- **Coverage (tools exercised per stream) is reported, not enforced**, and the region weight tilt is
  per stream (configured AV2-only tools), not per region: per-region attribution needs symbol positions
  the inspect tool may not give, and an optional build must not change the kept set.
- **No streams are timed at record time** (timing varies by machine and would change the kept set);
  the plain-C reference must still decode each stream well inside 20 s, which is unmeasured.

## Open risks

- The checking image does ~300 encodes with a plain-C AVM encoder at build time; its build time is
  unknown and could exceed the 7,200 s limit or the platform's own.
- If the checking image is rebuilt after a long session and a fetch fails, the session is lost; the
  sources are pinned commits on GitHub and code.videolan.org.
- Some planned encoder switches may not exist in avmenc v1.0.0 (they are logged as refused in
  `meta.json`, and the stream keeps the encoder default).
- dav2d at its pinned commit may disagree with AVM v1.0.0 on whole tool families (it tracks AVM's main
  branch), which would zero-weight many streams and fail the record gate.
- The probe registered for this design (recall gates P1/P1b, then two 4.5 h sessions and a mid-tier
  session) has not run; the band is unmeasured.

## Packaging

```sh
python3 -I scripts/stage_private.py <private store> <AVM v1.0.0 checkout>
python3 -I scripts/package.py            # bundle under experiment/dist/flat/<hash>/
python3 -I checks/dry_run.py
```

## Development log

### 2026-12-03

- Built the first complete task tree from the design, its adversary review and the probe
  registration's amendments A1-A9, with the design audit's change applied: at least 8 tools per
  stream outside F1's lossless and DC/directional rungs, 6-9 frames in F2-F4, and a weight of 2 for
  streams with at least 3 AV2-only tools.
- Followed the separate checking image format: the expected output is recorded in the checking
  image's own build from a private plan; the reference solution's AVM tree and the private plan are
  git-ignored and staged into the bundle.
- Checked locally without Docker: ruff, the dry run of the checking logic on fixtures built from
  sample grids, the source manifests against the downloaded checkouts, a sparse fetch of three spec
  files by commit, and the brief's size, characters and wording.
- Not done: any image build, any platform run, the probe, the QA passes and the independent hygiene
  and format reviews. Next: those reviews, then upload, reference and no-op twice each, the audit.

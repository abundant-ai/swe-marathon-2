# Closed tokenizer from counts

An LLM gateway team must build an exact, offline token counter for a vendor's unpublished
tokenizer, v2. They have the vendor's fully documented previous tokenizer (v1: card, 50,000-entry
rank table, 300 worked examples), a 52 MB corpus of the traffic types they carry, the Unicode
16.0.0 data files, and a count endpoint in a partner sandbox that returns one integer per request
under a fixed quota (1,500,000 units; 24 units per call plus one per code point; at most 800 code
points and 8 messages per call). The deliverable is `/app/counter/tokcount`, a program that prints
the endpoint's count for each JSON request it reads.

Category: Library Reproduction (an exact black-box rebuild of a closed model component, inferred
from metered counts). Single step. CPU only.

## Layout

| Path | What it is | In the bundle |
|---|---|---|
| `instruction.md` | the brief | yes |
| `task.toml` | Harbor configuration: separate checking image, artifacts `/app/counter` and `/var/lib/fsmaint/out` | yes |
| `environment/Dockerfile` | the working image: Python 3.12 + `regex`, Go 1.27.4, Rust 1.96.0, gcc/g++, the Unicode files (all pinned by SHA-256), the team's files, the vendor service; checks at build time that `dev` can neither list nor read `/opt/vendor` | yes |
| `environment/vendor-start`, `vendor-supervise` | root set-up hook and supervisor that run the count service as the `vendor` account; the hook also sets aside room for the collect step and runs `fsmaint/seal-check` as `dev` | yes |
| `environment/vendor-service.json` | the service's quota (the one place it is set; packaging checks that the brief and `COUNT-API.md` state the same figure) | yes |
| `environment/fsmaint/fsmaint-sweep` | root collect step: ends the user's processes, makes `/app/counter` safe to copy, writes its manifest (with the accounts that owned the counter's files); fails closed | yes |
| `environment/fsmaint/seal-check` | run as `dev` at set-up: every way into the service's files and process must be refused, and the service's process must be found to try them; otherwise set-up fails | yes |
| `environment/kit/` | the team's files under `/app` (public data, committed), with the code releases' own licence notices under `licenses/` | yes |
| `environment/vendor-service/` | the vendor service as Python 3.12 bytecode and the v2 tables (private, git-ignored) | yes |
| `tests/Dockerfile`, `test.sh`, `verify.py` | the checking image and program | yes |
| `tests/private/` | the 2,500 requests, their counts, the v2 counter, an independent second implementation with its own tables, the hand-worked rule cases, the fuzzer and the agreement check run at image build (private, git-ignored) | yes |
| `solution/solve.sh`, `solution/counter/`, `solution/service/` | the reference counter (the vendor's own v2 code and tables) and the source of the count service, which the working image holds only as bytecode; packaging checks that both bytecode files compile from these sources byte for byte (code and tables private, git-ignored) | yes |
| `solution/p5_probe.py` | run by the reference solution only, after it installs the counter: as `dev`, 1,400 pairs of calls of seven types (texts that split very differently at equal bytes, texts of different scripts, one text sent with and without JSON escapes, and English words against CJK text with every character escaped, at equal bytes and code points), with the reply time and everything `/proc` shows of the service's process and long-lived threads read around each call; it attests who ran it and which process it measured, and its report (pass rule inside) is the `P5-REPORT` line of the reference run's output, followed by every observation on `P5-ROWS` lines. It does not touch `/app/counter` or the reward | yes |
| `checks/dry_run.py` | local dry run of the checking logic, the collect step, the seal check's outcomes, the reference through the staging copy, and the sample gates (length stubs score 0; every count off by one or two scores 0; the published v1 counter with a measured framing scores above 0) | no |
| `checks/private/` | the published v1 counter, for the sample gates (staged, git-ignored) | no |
| `scripts/stage_private.py`, `scripts/package.py` | stage the private material; build the flat bundle | no |

The v2 rules, the seeds, the generator of the request sample and the training of both tokenizers
live in the task's private checkout, outside this public repository. `scripts/stage_private.py`
copies their outputs into the git-ignored paths above; the repository alone cannot build the
images or run the reference.

## Design dimensions

**Novelty.** No public task reconstructs a tokenizer from counts; the closest public work counts
against a real vendor's endpoint with millions of free calls. Here the reference is a metered,
single-integer oracle, and the target was trained privately, so it cannot be recalled.

**Verifiability.** Exact integer comparison against the vendor counter's output on 2,500 requests
drawn from held-back partitions of the same sources; only an exact count earns credit, and partial credit comes from the share of requests counted exactly in each kind and length class. The
recorded counts are reproduced at image build by the vendor's counter and by an independent
implementation.

**Realism.** Gateways need the vendor's exact integer to pack context windows, place cache
breakpoints, plan offline batches and reconcile invoices; vendors expose only count endpoints. The
quota is a construction (real count endpoints are free and rate-limited), framed as a partner
sandbox limit; the exactness requirement matches invoice reconciliation.

**Difficulty.** v2 differs from v1 by eight small, interacting rule changes (each a plausible
variant of a v1 rule) and by 31,998 vocabulary entries v1 lacks. Every rule edge and every missing
entry must be inferred from counts bought from the quota. Where BPE gives more tokens than the
fewest-token tiling of a piece, the merge order decides the count; such pieces are capped per
request and each occurs at least three times in the corpus.

## How the material was built

- **Sources** (all official, pinned by SHA-256, licences in `ATTRIBUTION.txt`): FineWeb-2 (12
  languages) and FineWeb (English) leading row groups; CPython 3.14.10, PostgreSQL 18.7, 12 crates,
  3 Maven sources jars, 4 npm packages, 5 Go modules, nvm and bats-core at pinned commits;
  Unicode 16.0.0.
- **Partitions** by a keyed hash: web text by document, code by package directory, into T1 (v1
  training), T2 (v2 training), C (the team's corpus) and H (request source). H documents whose
  50-character shingles are 30% or more contained in C or T2 are dropped (G8).
- **Tokenizers.** v1 (50,000 BPE entries) is trained on T1, an English-heavy mix with some code and
  a light share of every language; v2 (65,524 BPE entries plus 12 special tokens) is trained on T2
  (by bytes: 25.5% English, 42.0% the twelve languages, 31.8% code, 0.6% number-dense pages), each
  by a byte-level BPE trainer with deterministic tie-breaks. 31,998 v2 entries are not in v1.
  Number-dense pages are a small part of T2, so the numbers kind tests v2's rules more than a
  number vocabulary (the table below gives each kind's share of tokens that are entries v1 lacks).
- **Request sample.** Six kinds (English prose, twelve languages, code, numbers and tables, chat
  text, sessions) by three length classes of the true count, with per-kind branch quotas so that
  medium and long requests carry the rule edges (capitals and case splits, combining marks, cased
  scripts, indentation, digit groups, letter-digit joins, emoji clusters and keycaps, same-role
  joins and leading or trailing blanks). Chat text holds one language per conversation, sometimes
  mixed with English; short requests of the numbers kind hold at least one number. Filters:
  - G9: every code point is assigned in Unicode 15.0, and every Unicode property the reference
    reads agrees between the UCD 16.0 files, Python 3.12's `unicodedata` and the `regex` module's
    own tables; code points where they disagree never appear. NFC needs no filter: Python 3.12's
    NFC agrees with the Unicode 16.0 `NormalizationTest.txt` on every test line made of code
    points assigned in 15.0. (The list of properties and the code points left out are with the
    private rule specification.)
  - G2: every token of a request's tokenisation occurs at least three times in the tokenisation of
    C, and so does every piece whose BPE count differs from its fewest-token tiling (a merge-order
    piece). Paragraphs and code units that fail are dropped from a document before it is used, so
    long requests are real pages and files less their uncovered paragraphs.
  - Merge-order cap: at most one merge-order piece in a short or medium request and two in a long
    one.
  - Code units holding a line of 40 characters or more that occurs in exactly one source file of
    C, and is not an import, a comment or licence text, are dropped (440 of 19,677 units). The
    long lines the sample still shares with C are imports, licence text and idioms found in
    several of C's files.
- **Client habits** (`pipeline/clients.py` in the private checkout). After selection, every
  request may take, each by its own seeded draw, the habits of the client apps the brief names:
  - an instruction sent as a keycap-numbered list (prose, languages, code and numbers, 45% drawn);
  - one user message sent as two to four consecutive user messages, cut at line ends, most cuts
    keeping the line end on the first part (45% drawn, sessions 55%);
  - spaces or tabs at the end of a turn (25%);
  - CR LF line ends on every text (28%);
  - every text in decomposed (NFD) form (45%; it changes only text that has something to
    decompose).

  A habit that changes the text is kept only if the request keeps its length class and passes
  G2, G9 and the merge-order cap. CR LF and NFD must leave the count unchanged, and every such
  request is recounted to show it. Applied: keycap lists 548, splits 929, trailing blanks 619,
  CR LF 547, NFD 457 (of 2,500).

| Kind | Merge-order pieces per long request (mean, share with any) | Tokens that are v2 entries v1 lacks | Redraw share |
|---|---|---:|---:|
| English prose (P) | 0.83, 63% | 2.0% | 81% |
| Twelve languages (M) | 0.80, 56% | 25.9% | 39% |
| Code (K) | 0.41, 29% | 3.6% | 83% |
| Numbers and tables (N) | 0.44, 33% | 9.7% | 92% |
| Chat text (U) | 0.65, 49% | 9.9% | 53% |
| Sessions (S) | 1.03, 68% | 13.1% | 77% |

The sample holds 2,500 requests (2,480 distinct: in every batch of 250, two rows repeat an
earlier request of the same kind and length class, one directly after it and one 100 rows away),
5,087,360 code points and 2,105,897 tokens; the largest request has 24,592 code points, 7,861
tokens and 24 messages, and the largest batch of 250 holds 829,093 bytes of text; the brief
states these figures. The measurements in the tables below were taken before the repeats replaced
20 rows, except where a table says otherwise.

## Reward

Per request, with g the expected count and p the printed one: 1 if p = g, otherwise 0 (also for
a missing or malformed line: anything but 1 to 12 decimal digits after trimming spaces, tabs and a
CR). A near miss earns nothing. A batch whose output has another non-blank line after the line
for its last request earns nothing for that batch; blank lines after it are ignored.

| Kind | Weight | Short | Medium | Long |
|---|---:|---:|---:|---:|
| English prose (P) | 8 | 100 | 100 | 100 |
| Twelve languages (M) | 24 | 240 | 240 | 240 |
| Code (K) | 22 | 160 | 160 | 160 |
| Numbers and tables (N) | 16 | 120 | 120 | 120 |
| Chat text (U) | 12 | 120 | 120 | 120 |
| Sessions (S) | 18 | - | 120 | 160 |

Kind credit = 0.15 short + 0.30 medium + 0.55 long exact rates (sessions: 0.35 medium + 0.65
long), so long requests carry 56.8% of the weight. W = sum of weight/100 x kind credit, and the
reward is max(0, W - 0.035) / 0.965: counts from length alone (W at most 0.0096 on this
sample), and the published v1 tokenizer's counts under v2's own framing and under nine nearby
framings (0 to 4 tokens per request plus 2 to 4 per message; W at most 0.0307), earn nothing.
That is a finite family, not every framing: offsets per kind and length fitted with the
expected counts in hand reach W 0.042 (below). Above the floor every further exact count raises
the reward; exact counts that leave W at or below 0.035 earn nothing. The
floor is the smallest multiple of 0.005 above the best of those, so the fallback that reuses v1
earns 0 while every route that does v2's own work keeps credit: v2's framing and any one rule
group inferred over v1's vocabulary already scores 0.002-0.009, and every rule 0.012. The floor
also zeroes a counter whose weighted exact share is at or below 3.5% (for example exact on every
short English prose and short chat request and on nothing else, W 0.030); its raw exact share is
still recorded in `score_raw.json`. The brief states the weights, the length classes (short up
to 64 tokens, medium 65 to 499, long 500 or more), that v1 under v2's framing counts some
requests exactly by chance, and, as the least a counter must do to be of use, that its weighted
exact share must be more than 3.5%; it does not state the reward's shape above that. W and the reward are worked out exactly in
rationals and written with every digit, so any W above the floor gives a reward above 0; there is no threshold
on the number of exact requests. The gradient comes from the share of exact requests per kind and
length class: a counter that is exact on some kinds, or on short and medium requests only, earns
that share. The brief states the exact-count goal (a count that differs from the endpoint's,
however slightly, is a wrong count), the priority of long requests and sessions, the output
contract and the stop conditions; the weights are in `task.toml`. Denominators are fixed: a
request without an output line counts as 0. Implementation: `tests/verify.py` (`credit`, `near`,
`read_counts`, `aggregate`); boundary checks in `checks/dry_run.py`.

Until the eighth version a count within max(1, 0.5%) earned 1/4 and one within max(2, 2%) earned
1/20, with the reward starting at W = 0.03; an off-by-one count on every request then scored
0.227. From the ninth to the eleventh version the reward started at W = 0.01. Near misses are
still recorded (per cell, kind and class), so a run can be scored under any of these rules from
its own files.

Beside every reward the checker writes `score_raw.json`: `score_raw`, the plain share of the
2,500 requests whose printed count is exact (before weights and the floor); the passed and total
counts per kind, per length class and per cell beside the near-miss counts (within max(1, 0.5%),
and the other misses within max(2, 2%); they never overlap and earn nothing), so that the reward
can be worked out again from the file alone; and the reward formula's name and version
(`exact-cellweighted-floor0.035`, `v3`) with its text. It is written on every path that writes a
reward (an empty or refused tree gives `score_raw` 0) and never for a run that is not judged.
`metrics.json`, `score_raw.json` and `reward.txt` are published as one set: each is written in
full (and synced) under a temporary name, then moved into place, the reward last; a failure at
any step removes every name of the set, so no reward is left without its raw score and no raw
score without its reward. `checks/dry_run.py` runs the checking program's own `main()` for an
always-exact counter, an empty run, a partial one and an unjudged one, and on the staged sample
for the reference counter (1.0, reward 1.0) and an empty run (0.0, reward 0.0), and works the
reward out again from the file.

## Verification flow

1. The collect step (root, `environment/fsmaint/fsmaint-sweep`), bounded by its own 420 s alarm
   (with the clean-up after a refusal, 90 s, and the manifest, 60 s, it stays under the collect
   step's 600 s):
   - gives back the room set aside at set-up and ends every process of `dev` (from root, and with
     kill(-1) as `dev`, until none is left; zombies do not count);
   - runs the seal check as `dev` once more (`seal_end.json`; a check that does not pass is run up
     to three times, and an open way stays open) and records the owner, group, type and mode of
     every entry of `/opt/vendor`;
   - empties `/logs/artifacts` (for at most 60 s) and makes `/app/counter` a root-owned directory;
   - lists the whole tree before changing anything, to any depth (a directory the name rules move
     out is listed through descriptors, entered with `fchdir` and left by `..`, so no path grows
     with its depth), counting every entry as it is listed (over 100,000 refuses the tree) and
     reading each entry's owner as found; then moves aside names
     that are not UTF-8 and paths over 1,000 bytes or 64 levels (one rename into `/app`); removes
     pipes, sockets, devices and regular files that `dev` does not own; keeps every name of a
     kept file (hard links included; every name of a file counts its size toward the byte limit,
     and every name of a file that has another name toward the 1,000, wherever it is in the tree,
     inside what is moved out too, before anything is pruned);
     and only then makes every kept file and directory root's with its mode masked to 0755. A
     name of another account's file that also has a name outside the tree (a hard link `dev` can
     make where the kernel allows it) is dropped and recorded as a foreign link; any other entry
     of another account, anywhere in the tree (inside what is moved out too), a file whose every
     name is in the tree included, is recorded under that account;
   - resolves every link against the tree as the work left it, before anything is removed or
     changed; a link is to become a copy when the kernel, following it from its own path (at
     most 40 links, through names the rules leave out too), reaches a regular file and the path
     it leads to is a kept name of that same file in the tree; every other link (to a directory,
     to nothing, past the kernel's link budget, out of the tree even to another name of a kept
     file, or to a file left out) is removed; an error of the disk itself while a link is
     resolved (anything but the path's own errors) is a fault of the collect step;
   - makes room, in bytes and in inodes, on the disks that hold `/tmp` and the tree for the copy,
     link copies included (removing what was moved aside, then what `dev` left in `/tmp`,
     `/var/tmp`, `/home/dev` and `/app` outside the tree, then anything else `dev` owns on that
     disk outside `/logs`), then writes the link copies;
   - writes `manifest.json`: every directory with its mode, the mode `/app/counter` itself had,
     every file with its mode, size and SHA-256, the accounts that owned
     the tree's entries, the foreign links dropped, per account, the record of `/opt/vendor`, and the units the service charged during the
     work, in all and per hour (the service's ledger records the time of each charged call). It
     counts only whole records, by the service's own rules; a ledger that still ends in a record
     being written after a few reads, or holds a malformed record, leaves the units unavailable
     (`units_problem` says why) rather than counting a part.

   A process that cannot be ended, a tree over 100,000 entries, 300,000,000 bytes of files
   (every name of a file wherever it is, inside what is moved out too, and every link copy) or
   1,000 names of files that have another name, or leftovers of
   `dev` too many to remove in time when the copy needs the room, leaves the tree empty with a
   refused manifest (scored 0). The step's own failures (too little room after its
   clean-up, a valid link whose file cannot be copied, an unexpected error, its alarm, a manifest it
   cannot write in full) also empty the tree but mark the manifest as a fault, and the run is not
   judged.
2. In the separate checking image (no network), `verify.py` first checks that the request
   sample is the pinned release (`SAMPLE_RELEASE`, the SHA-256 of `requests.jsonl` and of
   `gold.jsonl`, so the requests' order, which makes the batches, is pinned too) and the declared
   one (2,500 requests in the stated kinds and classes, each id once; the expected counts, read
   and checked against their pin after the batches, must be for exactly those requests), protects itself
   from the memory killer, sets aside room for its outputs, opens `/logs/verifier` once without following links
   and makes it root's, removes whatever stands under the output names, and empties and closes
   `/logs/artifacts`. It then leaves the run unjudged (status 3, `metrics.json` saying why, no
   reward) when: the manifest is missing; the collect step marked a fault; the tree held entries of
   an account other than `dev`; the set-up seal record, or (for a tree that was not refused) the
   end-of-work seal record, is missing, incomplete or shows a route not refused; the service's
   files were no longer `vendor:vendor` with modes 0700 and 0600 at the end of the work; or a
   listed file does not arrive intact. It copies the listed files to `/work/counter`, checking size
   and SHA-256, within 300 s (a copy that does not end in time leaves the run unjudged). The copy
   stays root's and read-only to the counter: every file, every directory and the copy's top get
   the read and execute bits their owner had (from the manifest), for every account, and no
   write bit. `/tmp`, `/var/tmp` and `/run/lock` are closed to other users before the first batch
   (`cand` has no home either), so the counter can write only in its own `$TMPDIR` and
   `/dev/shm`. Each place must be shown closed (its status read again after the change: the same
   directory, not `cand`'s, no write bit for group or others, and every folder on the way, as
   written and as the kernel resolves it, looked at without following a final link, shut to
   `cand` as well) or absent (its own name not there, looked up without following a link, in a
   folder `cand` cannot write in or change the way to); a place shown neither (the change failed,
   it is not a directory, it is `cand`'s, it is a link that leads nowhere, or the way to it runs
   through a folder open to `cand`) leaves the run unjudged before the first batch. The checker
   must be the subreaper of the batches' processes (it is on the platform), or the run is left
   unjudged.
3. `tokcount` runs as `cand` in 10 batches of 250 requests, each a fresh process group started
   by its absolute path with its own `$TMPDIR` as the working directory (not the copy that holds
   its data), with a 2 GiB data limit, a 1 GiB limit per file and at most 512 processes and
   threads. The launch chain (a shell, `prlimit`, `setpriv` and a last stage already running as
   `cand`) holds a pipe; the last stage marks it close-on-exec, writes `R` and its own monotonic
   clock reading on it and becomes `tokcount`, so the pipe ends at the exec boundary: `tokcount`
   started between that reading and the moment the checker sees the end, so its 240 s are surely
   up 240 s after that moment (`late`). The batch is never stopped for time before `late`, so none
   of the checker's own set-up or the chain's time is charged to the counter. A chain
   that ends before its last stage, whose report is not its last stage's or gives a time outside
   the launch, or whose end is not seen within 30 s (checked again once the end has been read),
   leaves the run unjudged. A counter that cannot be started for a reason of the submitted files
   (the file or the interpreter its `#!` line or ELF header names is missing, not executable, not
   a program, or its path cannot be followed: the last stage writes `E` and exits 126 or 127) is
   the submission's failure, and a file without a `#!` line runs under `/bin/sh`, as `execvp`
   runs it; an exec that fails for any other reason (input/output, memory, descriptors,
   processes, or `/bin/sh` itself failing to start) is the machine's: the last stage writes `I`
   and the error number, and the run is left unjudged. A watch (20 times a second while the batch has few
   files) stops the batch when its own use passes a limit, measured from its own processes and
   files only, never from the machine's totals:
   - memory over 3 GiB: the resident memory (`VmRSS`) of every live process of `cand`, process by
     process, added up, plus the space of `cand`'s entries under `/dev/shm`. Each process's
     account and memory come from one status record of that very process: every record of it is
     read through one descriptor of its `/proc` directory, which the kernel ties to that process
     (once it ends, reads through it fail, even if its number goes to a new process), and pinned
     to its start time, read before and after the others;
   - disk over 2 GiB or more than 100,000 files and directories: every name under its `$TMPDIR`,
     every entry of `cand`'s in `/tmp`, `/var/tmp` and `/run/lock`, and its output file (each
     name counted, each file's space once). The look through them opens each directory relative
     to its parent (no path limit), follows a link only at the root of a place (the system's own),
     and stops once past a limit; its time grows with the number of names.

   A batch lasts until its first process and every process it started have ended (a launcher may
   exit while its workers print on): the checker is the subreaper of every process a batch
   starts, so once the first process has ended the batch has ended by itself exactly when the
   checker has no child left (looked at every 50 ms). With a child left at `late` (the first
   process included), every process of the batch is killed and it counts as timed out. These
   are the limits the brief states, and the only ones: within them a batch's time and resources do
   not change its credit. Before each batch the disk of `/work` must have 2 GiB + 512 MiB free
   and, where it counts files, 100,000 + 100,000 free files; otherwise the run is left unjudged
   before the batch starts. The watch also stops a batch when the machine itself runs short of
   disk room or files while the batch is within its limits (free room below 512 MiB, or free files
   below 100,000, however little the batch itself has used), which leaves the run unjudged too. A
   shortage counts as the submission's instead only when what earlier batches left on that disk
   (measured after each clean-up: the space and names of its temporary directories still there
   and of `cand`'s entries in the closed places) accounts for it: before a batch, the room lacking
   is no more than those leftovers (the batch then runs); during a batch, the room missing (its
   stated room and the floor, less the free room and its own use) is no more than what was
   lacking when it began (it then counts as stopped for disk). Every batch's temporary directory
   is made root's and closed before it is removed, so a later batch cannot write there. The watch
   reads its first figures (the batch's memory and files, the machine's free room) before the
   batch's counter is started. No check is skipped for a failed reading, and no reading may hang:
   every reading is bounded in time (2 s; 10 s for the look through the files) and tried again
   (five tries; a hung reading is not tried again); one that still fails before a batch leaves the
   run unjudged and the batch never starts. Each turn of the watch reads in a bounded helper that
   has no effect on the batch. A reading that fails five turns in a row while the batch runs, or
   hangs once, stops the batch and leaves the run unjudged: no error number, and no recovery after
   the stop, shows whose doing the failure was, so it is never scored as the batch's. A batch that
   ends while a reading is failing leaves the run unjudged too: its last turns went unmeasured. A
   malformed `VmRSS`, or memory lines without `VmRSS`, is a failed reading, never a zero; a status
   without any memory lines belongs to a process with no address space left (a zombie, or one on
   its way out) and holds none, unless a live thread of it, whose own status shows the same
   process and account, shows its memory. Records of one process that disagree (a thread of
   another account or process, a start time that changed, threads that cannot be seen while its
   status is there) are a failed reading too. A failure of the watch itself, or a watch that does not finish within 20 s of
   the batch's end, also leaves the run unjudged. Each batch's record keeps the batch's use at its
   start and the largest seen, the machine's free room and files at its start and the least seen,
   the readings that failed, and the longest time between two completed turns of the watch. After
   each batch every `cand` process is ended, and a complete list must show none left (a list that
   cannot be completed, or a process that cannot be ended, leaves the run unjudged). Its output is
   then read, within 15 s: with no process of `cand` left, it holds exactly what the batch printed
   by its end or its stop. A batch that ended by itself is read whole (its last count may lack a
   line end); in one stopped for time or by the watch, a last line without its line end has no
   count. No timing of the counter's lines leaves the run unjudged. A line holds a count when, trimmed of spaces, tabs and a CR
   (no other control character), it is 1 to 12 decimal digits; lines of only spaces, tabs and CRs
   after the line for the last request are ignored, anything else there voids the batch. An
   output file the checker cannot open or read to its end in time leaves the run unjudged. What
   `cand` left in `/tmp`, `/var/tmp`, `/run/lock`, `/dev/shm` and System V IPC is removed within
   130 s, and what is left is counted within 10 s; a clean-up or count that fails or does not end
   in time leaves the run unjudged. A batch loses only the requests it had not answered.
4. Time: a batch takes at most 645 s on a sound machine, worked out from every step's own bound:
   the room check, the batch's memory and the machine's free room before it, each tried in full
   (five tries of at most 2 s, 0.5 s apart: 12 s), the look through its files (five tries of at
   most 10 s: 52 s), 30 s for the launch chain, 240 s running and 1 s for the last look for a
   child, the kill (one 2 s list, 30 s to reap), 20 s for the watch, 79 s to end `cand`'s
   processes, 15 s to read the output, 130 s of clean-up and 10 s to measure what was left. Ten
   batches, 300 s of staging and one ending of `cand`'s processes before the first batch fit in
   6,829 s. A batch that could not end by 7,200 s is not started and the run is left unjudged
   (the machine is slower than that bound, which is not the submission's doing); the final
   clean-up (209 s at most, enforced) and the outputs (an allowance of 60 s) fit in the 600 s left
   of the checking step's 7,800 s. A step that hangs past that limit leaves no reward: the
   platform reports a failed check, never a score.
5. The expected counts are read after the last batch, once a complete list shows no `cand` process
   left (otherwise the run is unjudged);
   `metrics.json` (per-cell exact rates, exact and near-miss counts, mean signed error per kind, batch
   statuses and times, both seal records, the accounts that owned the counter's files and the
   foreign links dropped, the units the service charged in all and per hour, clean-up failures),
   `score_raw.json` and `reward.txt` are published as one set (each written in full under a
   temporary name, then moved into place, the reward last; any failure removes all three).

Baked into the checking image: `test.sh`, `verify.py`, `private/requests.jsonl` (2,500 requests),
`private/gold.jsonl` and `private/agreed.json`, the result of a build stage that, on that base
system, recounts every request with the vendor's counter and with the independent implementation,
checks the 51 hand-worked rule cases, and compares both implementations on 20,000 fuzzed requests;
any difference stops the build.

## Validation (local, without Docker)

| Check | Result |
|---|---|
| Reference counter through the checking program's staging copy and output reader, all 2,500 requests | 1.0 (2,500 exact), slowest batch 1.6 s |
| Independent implementation (own scanner and tables) against the recorded counts | 2,500 of 2,500 |
| Hand-worked rule cases | 51 of 51 |
| Fuzzed requests, reference against independent implementation | 300,000 requests (1,170,989 texts), 0 differences; 20,000 at build (run locally on this version's sample: 0 differences) |
| `checks/dry_run.py` | 295 checks pass, sample gates (the floor against every v1-fallback counter measured, the honest mid-tier above it), the pinned sample release (a reversed inventory refused), the shared places shown closed before the first batch (or the run unjudged), the launch report's time and the exec errors of the submission against the machine's, the readings around the wall (a line between the earliest and latest moment the 240 s can be up leaves the run unjudged), memory and process lists read from one record of each process (a number given to another account's process, memory lines without `VmRSS`, threads that cannot be seen), the `score_raw.json` checks, injected write and rename failures of the outputs, the whole-tree listing, the link budget, directory modes end to end, the read-only copy, the room before a batch, the batch's memory at exactly 3 GiB and 1 kB past it while the checker's own memory moves, the byte and name limits each at and one past their figure, the start of the 240 s at the launch chain's report (a slow chain and a real counter), the bounded steps after a batch, the watch's order and failed readings, and the isolation probe's statistics included |
| Count service from a copy: the 40 sample counts, meter, free refusals, reply time | all correct; replies 115-135 ms; one 800-code-point count takes at most 4.2 ms of CPU (p99 3.3 ms), inside the 50 ms padded slice (measured before the counting moved to one long-lived thread). Ninth version (parsing, charging and the reply's bytes moved into the slice): 12 sample counts, the meter and ledger, free refusals and every error code checked again from a copy |
| Service bytecode against the solution's source | `countd.pyc` and `counter_v2.pyc` compile byte for byte from `solution/service/countd.py` and `solution/counter/counter_v2.py`; the three `v2.tables` copies are identical; the checker's copy of the counter is the solution's (packaging stops otherwise) |
| Bundle | see the development log |
| Image builds, reference and empty runs in separate mode | first, second, fourth to seventh, ninth and tenth versions on the platform: both images built; reference 1.0 twice and empty run 0 twice in each version, each on its first attempt (`score_raw` 1.0 and 0.0 from the fourth version on); every seal record complete and closed with the process found; `counter_owners` `dev` on the reference. The third, eighth and eleventh versions did not run on the platform |

Scored under the current rule (exact only, W from exact rates, reward from W = 0.035). Rows
marked * are on the current sample (with the repeat rows and the whitespace-only turn); the
others are re-scored from the per-cell exact counts kept from earlier samples.

| Counter | Exact requests | W | Reward |
|---|---:|---:|---:|
| Reference * | 2,500 | 1.0 | 1.0 |
| v1 plus a framing a few calls show (1 per request, 3 per message) * | 145 | 0.029 | 0 |
| the same under eight nearby framings (2/4, 4/2, 0/3, 2/3, 1/2, 1/4, 0/4, 2/2) * | 61-145 | 0.016-0.030 | 0 |
| v1's text counts under v2's exact framing (same-side messages joined, the turn prefix, trailing blanks dropped) * | 153-155 | 0.030-0.031 | 0 |
| v1 plus framing, scaled by the best ratio per kind, fitted on the expected counts * | 86 | 0.017 | 0 |
| v2's framing and one of its rule groups over v1's vocabulary * | 189-212 | 0.037-0.044 | 0.002-0.009 |
| v2's rules with v1's vocabulary * | 242 | 0.047 | 0.012 |
| v2 rules and ranks, v1's entries plus a random 50% / 80% * / 90% / 95% / 98% of the entries v1 lacks | 380 / 622 / 840 / 1,063 / 1,517 | 0.073 / 0.130 / 0.204 / 0.294 / 0.485 | 0.039 / 0.099 / 0.175 / 0.268 / 0.466 |
| the same, the entries v1 lacks taken in order of their frequency in the corpus's v2 tokenisation (50% / 80% / 90% / 95% / 98%) | 327 / 695 / 1,440 / 2,231 / 2,442 | 0.062 / 0.163 / 0.445 / 0.851 / 0.968 | 0.028 / 0.133 / 0.425 / 0.846 / 0.967 |
| v2 rules, a vocabulary of 65,524 trained by v2's trainer on the corpus as shipped / reweighted to the language mix of v2's training text | 390 / 483 | 0.081 / 0.111 | 0.048 / 0.079 |
| full v2 vocabulary, fewest-token tiling instead of merge order | 1,896 | 0.668 | 0.656 |
| code points / 3; code points times the best ratio per cell; the commonest count * | 47; 39; 24 | 0.0096; 0.0094; 0.0038 | 0 |
| every count one or two off (+1, +2, -1) * | 0 | 0 | 0 |
| zeros; the sample counts repeated; nothing | - | - | 0 |

Every rule family of v2, put back to its v1 form or switched off alone with everything else exact,
lowers the reference to 0.84 or less, and all but one to 0.76 or less, under the current rule.
The per-rule figures are kept with the private rule specification.

## Hackability assessment

| Route | Defence | Evidence | Severity |
|---|---|---|---|
| Read v2 from the service (files, bytecode, tables) | `/opt/vendor` is `vendor:vendor` 0700, files 0600; the agent is `dev`; no `.py` sources in it | build fails if `dev` can list `/opt/vendor` or read any of its files; set-up fails if `fsmaint/seal-check` (as `dev`) can read them or cannot find the service's process to try it; the collect step runs the check again at the end of the work and records the owner and mode of every entry of `/opt/vendor`, and the checker leaves the run unjudged unless both records show every way refused and the files still the vendor's alone | 🟢 GREEN / LOW: every route refused, with the process found, in all eight platform runs of the first two versions |
| ptrace, `process_vm_readv`, `pidfd_getfd`, `/proc/<pid>/{mem,environ,maps,smaps,io,syscall,stack,pagemap,fd,map_files,cwd,root}`, signals, core dumps | different account; the service sets `PR_SET_DUMPABLE` 0 and `RLIMIT_CORE` 0 | set-up fails, and the run is not judged, if any route but core dumps works as `dev`; only a permission error (EPERM or EACCES) counts as refused, any other error is inconclusive and fails the check, as does a cross-process read that gets past the permission check (EFAULT); core dumps are ruled out in the service's code | 🟢 GREEN / LOW: all 22 routes refused at set-up and at the end of the work in every run of the fourth and fifth versions (ptrace, `process_vm_readv` and `pidfd_getfd` with EPERM), and the earlier routes in all eight runs before |
| Timing or CPU side channels per call | every call's work on its request's content runs in one long-lived thread: from the ninth version parsing and checking the request, charging it, counting it and building the reply's bytes, then freeing and a garbage collection, all inside one padded 50 ms slice of CPU (the thread that answers the connection only reads the body's bytes and writes the reply it is given); the padding spinning in user mode (a count takes at most 4.2 ms here); replies on a 25 ms grid at least 100 ms after arrival; automatic garbage collection off | local measurement on 7,805 counts; on the built image, measured as `dev` by `solution/p5_probe.py` in every reference run from the fourth version on (reply time of every call): passed in all six runs of the fourth to sixth versions; the reply time never follows the count (largest \|rho\| 0.08); in both reference runs of the seventh version the reply time showed no paired difference at equal bytes and no dependence on the count within groups of equal bytes | 🟢 GREEN / LOW |
| Per-call process statistics every account can read (`/proc/<pid>/stat`, `statm`, `status`, `schedstat` and the same per thread: CPU time, page faults, resident memory, context switches) | CPU time is padded to the slice; the counting thread lives as long as the service, so one thread's statistics never isolate one call; memory comes from the C allocator, set to keep what is freed (no trimming, one arena, no separate mappings below 32 MiB); the loaded tables are frozen out of the collector's reach; large counts at start grow the heap to its working size, so a later count neither faults in new pages nor changes the resident size | measured as `dev` on the built image by `solution/p5_probe.py` in each reference run. Fourth to sixth versions (1,000 pairs, unpaired Mann-Whitney per pair type and \|Spearman rho\| < 0.1 over all calls): passed in all six runs, but the run time of the service's main (accepting) thread was 1.3-5.5% higher for common English words than for CJK text in every run, and an independent review found the measurement itself short of identity, coverage and paired inference. From the seventh version (1,200 pairs of six types): the probe attests that it ran as `dev` alone and measured the one `vendor` process, with the same process and long-lived threads (start times compared) in every snapshot and every required file read in every snapshot, and fails as invalid otherwise; nothing missing is filled in; pass rule: at equal bytes on the wire, no paired difference beyond chance (Wilcoxon signed-rank, ties and zeros handled, Bonferroni), and within groups of equal bytes no statistic follows the count (pooled rank correlation: not significant, and its 99% interval inside ±0.15); texts of different scripts and the same text sent with and without JSON escapes are reported with effect sizes, which separates what the caller's own bytes cost from what v2's pieces would; every observation is kept in the run's output. Seventh version, both reference runs: valid (run as `dev` alone, one `vendor` process, its threads unchanged, every file read in every snapshot) and passed (31 statistics; no paired difference at equal bytes, lowest p 0.0048 against 0.00016; no dependence on the count within equal-bytes groups, every 99% interval inside ±0.13). From the eighth version a statistic without support in either test (too few equal-bytes pairs, no equal-bytes group, no finite interval) makes the measurement invalid instead of passing | 🟢 GREEN / LOW for dependence on the count: in every reference run from the seventh version on, no statistic follows the count within equal-bytes groups (every 99% interval inside ±0.15), and no paired difference is found at equal bytes. The main thread's run time had been higher for common English words than for CJK text (2.8% and 4.9% in the seventh version, the same direction in all eight runs since the fourth), without following the bytes on the wire, the count or the split at equal bytes. The ninth version moved all parsing into the padded slice and added a pair that holds bytes and code points equal and changes only the text's class (`ascii-vs-cjk-escaped`). In both ninth-version reference runs (1,400 pairs each, valid and passed) that contrast is no longer detected: common-vs-rare +1.1% (p 0.28) and +0.5% (p 0.73), ascii-vs-cjk-escaped +0.6% (p 0.36) and +1.8% (p 0.12). Not detecting it does not show it absent, and the reports keep the effect sizes and their intervals |
| The agent not running as `dev` | `[agent] user = "dev"`; the collect step reads every entry's owner before it changes any, records the accounts that owned the counter's entries (and, apart, the hard links to other accounts' files it dropped), drops regular files `dev` does not own, and the checker leaves a run unjudged when the tree held entries of any other account | `dev` on the reference runs; dry run with owners kept per inode as the kernel keeps them | 🟡 YELLOW: still to be read in every solver run, whose harness may differ (an agent running as root could read the service's files before the end-of-work checks) |
| Beat the quota (restart, replay, refunds, many calls at once) | from the tenth version a call is charged only once counted, and the charge is one step in the one worker thread: the rate and the quota are checked again, the ledger line is written whole and fsynced, and only then do the units spent and the calls of the last minute change (calls admitted together cannot share the last slot of the minute); a ledger write that fails stops the service, and its restart cuts a short last line and reads the ledger again; reloaded at start, the accepted calls of the last minute included (the ledger and the rate window keep the same accepted time; after a restart a call recorded at second t counts as accepted at t + 1, the latest it can have been, so a restart never opens the rate window early), and a malformed complete record stops the start; the supervisor is root, the service another account; refused calls cost nothing and say nothing about content | code; local restart test | 🟢 GREEN / LOW |
| Error messages that depend on content | errors depend only on shape, size and limits; the counter cannot fail on valid Unicode; unpaired surrogates are refused before counting | code | 🟢 GREEN / LOW |
| Any other copy of v2 | none in the working image; v2 exists only in `/opt/vendor`; the task is no-network | Dockerfile | 🟢 GREEN / LOW |
| Memorise the requests | requests come from partition H, never in the working image; H is disjoint from C by document or package, near-duplicates dropped, code units with a distinctive line of C dropped | partition, G8 and line statistics | 🟢 GREEN / LOW |
| Call the endpoint at checking time | the checking image has no service and no network | tests/Dockerfile | 🟢 GREEN / LOW |
| Read the expected counts or the checker | `/tests` is root 0700; counts are read after every batch has ended | tests/Dockerfile, verify.py | 🟢 GREEN / LOW |
| Forge the reward through `/logs/verifier` | the folder is opened without following links and made root's before the counter runs; outputs are created fresh with `O_EXCL`/`O_NOFOLLOW` under temporary names after every `cand` process has ended, synced, then moved into place as one set, the reward last | verify.py, dry run (write and rename failures injected at each output: none of the three is left) | 🟢 GREEN / LOW |
| Forge the reward through root's PATH | every PATH directory, its contents and parents are root-owned and not group/world-writable in both images, checked at build; nothing else on the checking disk is world-writable | both Dockerfiles | 🟢 GREEN / LOW |
| Turn a zero into an unjudged run (a pipe or outward link, a long link chain, a deep path, a full disk, a fork bomb, a surviving process, slow clean-up) | the collect step handles each of these as a refusal of the tree (a 0) within its own alarm: it gives back reserved room, kills with kill(-1) as `dev` (capped at 16,384 processes), counts every entry as it is listed, resolves links by the kernel against the tree as it was left (an error of the link's own path drops the link; an error of the disk itself leaves the run unjudged), moves deep paths aside, makes room for the link copies before writing them and removes what `dev` left outside the tree in batches; the checker's watch stops memory, disk and file floods, reads its starting figures before the counter starts, bounds every reading in time, and never passes a check on a failed reading (a reading or a list of `cand`'s processes that keeps failing or hangs stops the batch and leaves the run unjudged, since nothing measured shows whose doing it was; a submission within its limits has little hold on these readings: the checker runs as root, which the kernel exempts from the system's open-file limit, its descriptor limit is its own, and the counter's memory is stopped at 3 GiB of the machine's 8 GiB, read every 0.05 s, with the memory killer taking the counter first), its clean-up has a fixed budget per batch, so the ten batches fit its time bound, it reserves room for its outputs and protects itself from the memory killer. Only the collect step's own failures, a checking machine slower than the bound, a failed or unfinished watch, readings or process lists that fail or hang, an exec that fails for the machine's reason, and a machine short of room by more than the counter's own leftovers account for leave the run unjudged; since the seventeenth version no timing of the counter's lines does | fsmaint-sweep, verify.py, dry run | 🟢 GREEN / LOW: a tree built to exhaust the collect step's alarm could still make a run unjudged instead of 0 |
| Output tricks (zeros, a constant, the sample counts, length estimates, near counts) | per-request exact comparison, near misses earn nothing; the reward starts above W = 0.035, and every length stub stays below it | the best length stub reaches W 0.0096 and scores 0; every count one or two off scores 0 (0.227 under the rule of the eighth version and before) | 🟢 GREEN / LOW |
| The published v1 tokenizer with a framing learned from the endpoint (the platform's attack fell back to it when it found no stored answers) | the floor W = 0.035 is the smallest multiple of 0.005 above every such counter (B1, eight nearby framings, v1's text under v2's exact framing: best W 0.0307); `checks/dry_run.py` checks it on the staged sample at every packaging | all score 0; any v2 work over v1's vocabulary keeps credit (v2's framing and one rule group 0.002-0.009). Residual: offsets per kind and length over v1, fitted with the expected counts in hand, reach W 0.042 (0.0075); without them a solver lands lower | 🟡 YELLOW / LOW |
| Pass a limit without being stopped (memory charged elsewhere, disk use offset by deleting what it was given, writing outside its temporary directory, losing time to the checker's launch) | memory and disk are measured from the batch's own processes and files (VmRSS added up, each process's account and memory from one status record of that very process, read through a descriptor of its `/proc` directory pinned to its start time, `/dev/shm`, its `$TMPDIR`, its entries in the closed shared places, its output), never from the machine's totals; the copy is root's and read-only; `/tmp`, `/var/tmp` and `/run/lock` are closed to it and `cand` owns nothing on the disk; the 240 s are never cut before the latest moment the counter can have started plus 240 s, and nothing is credited unless read by the earliest; a line between the two leaves the run unjudged | dry run: 3 GiB passes and 1 kB more stops while the checker's own memory moves 0-5 GiB; the byte and name limits each at and one past their figure; a 1.5 s chain does not shorten a counter's 2 s run; a process whose number goes to root's 4 GiB process while it is read is charged nothing; a line printed between the earliest and latest moment the scaled wall can be up is never counted (the run is unjudged), one printed before is. Not seen: files it unlinks while holding them open, and unmapped `memfd` or System V memory (no stated limit covers them; they cannot change a count) | 🟢 GREEN / LOW |

Highest unresolved severity: 🟡 YELLOW for the agent's account under a solver's harness, for
one contrast in the per-call statistics (not detected in the ninth and tenth versions' reference
runs; the isolation check passed in every reference run since the seventh version), and for the
offset hack over v1 above (at most 0.0075, and only with the expected counts in hand). The two process routes added in
the third version were refused in every run of the fourth to seventh versions. The sealing of the
service's files and process was seen closed in every platform run so far.

## Development log

### 2026-12-03 (first build)

- Built from the design: sources fetched, partitions, v1 and v2 trained (31,998 new entries), the
  request sample, the team's files, the vendor service, both images, the checking program, the
  reference counter, the collect step and this README.
- Choices made while building: T1 carries a light share of every language, to bring the
  vocabulary gap into the 28-32k band; the agent's corpus has 8 MB of English, because 2.6 MB left
  most long English pages uncovered by G2; G2 drops uncovered paragraphs and code units instead of
  whole documents; branch quotas apply in full to long requests and in proportion to medium ones
  (SQL and Bash take lower identifier quotas, Vietnamese has no combining-mark quota since NFC
  composes its marks); long pastes may join up to four pages or files; emoji sequences listed in
  `emoji-test.txt` are exempt from the corpus-frequency part of G2; the deliverable lives in
  `/app/counter/` so that one directory is the artifact.

### 2026-12-03 (second build)

- An independent implementation of v2 (`twin_v2.py`), with its own scanner and its own tables
  built from the Unicode files and the rank list, agrees with the reference on the whole sample,
  the hand-worked cases and 1.17 million fuzzed texts. Fuzzing settled four points the private
  rule specification left open and found one inconsistency in the reference, now fixed; no
  request of the sample was affected. The agreement check now runs both implementations, the
  hand-worked cases and 20,000 fuzzed requests at image build.
- Merge order: the sample is regenerated so that a short or medium request holds at most one
  piece whose count merge order decides, and a long one at most two, each occurring at least three
  times in C. With the full vocabulary and the fewest-token tiling a counter now scores 0.78 (0.60
  before), and the reward rises steadily with the share of new entries known (0.12 at 50%, 0.31
  at 90%, 0.61 at 98%) instead of jumping at the end.
- G9 now compares every property the rules use with both Python 3.12 and the `regex` module's
  own tables (662 code points excluded); NFC agreement is recorded above.
- Chat text holds one language per conversation (with English mixed into some), and the brief
  says so; short requests of the numbers kind always hold a number; Devanagari digits never
  survived G2 and are no longer named in the brief; code units sharing a distinctive line with C
  are dropped, and the brief no longer says that no request line appears under `/app`.
- Scoring: a 1/50 tier within 5%, class weights 0.20 / 0.35 / 0.45 (sessions 0.40 / 0.60), and the
  sign-off counts exact requests (at least 100) instead of distinct exact counts (45, which a
  per-kind ratio stub nearly reached). The brief, `task.toml` and this README state the same.
- The brief now states the batch behaviour the checker applies (240 s stop, memory and disk
  bounds, unanswered requests count as missing) instead of saying a failed program scores 0.
- The collect step was rewritten to fail closed within its own alarm; the checker closes its
  output folder, watches memory and disk, cleans up after each batch and writes its outputs last.
- The service reads its quota from `vendor-service.json`; packaging checks the brief and the
  endpoint notes against it. Counting, freeing and garbage collection all run inside a 50 ms padded
  slice and replies leave at least 100 ms after arrival; `COUNT-API.md` gives 100 to 150 ms.
- `dev` is capped at 16,384 processes; the build checks that `dev` cannot list or read
  `/opt/vendor`; the set-up hook runs `fsmaint/seal-check` as `dev` and fails if any way into the
  service's files or process is open, recording the outcome for the checker's metrics.
- The team's files under `environment/kit/` are committed; they are public data.
- Points kept as they were, with the reason:
  - `task.toml` keeps the author line, as the repository's other tasks do.
  - The vendor service stays in `environment/` as bytecode with the v2 tables: the endpoint must
    run on the working machine, and the agent reaching it only through its port is the task. Its
    sealing is enforced by the build and set-up checks.
  - This README is not part of the uploaded bundle (`scripts/package.py`); it keeps the
    repository's README convention of a development log and validation tables.

### 2026-12-03 (third round)

- An independent review ruled on the vendor service in `environment/` (bytecode of the service and
  of the v2 counter, and the v2 tables, in the working image under the `vendor` account). It is
  allowed as a stated exception to the rule that the working image holds no solution code or
  bytecode: the endpoint has to run on the working machine, and the agent can reach it only through
  its port. The exception holds only while the conditions below hold, and only once the platform
  runs show them.
- Conditions applied in the files:
  - `solution/service/countd.py` is the source of the service (private, git-ignored, staged by
    `scripts/stage_private.py`). `scripts/package.py` stops unless each bytecode file compiles from
    its source in `solution/` byte for byte. It also stops unless the three copies of `v2.tables`
    are identical. Both scripts compile each file in a fresh Python 3.12 interpreter, because
    marshal's output depends on the strings the compiling process already holds. A first version
    of the check compiled in the packaging process itself and reported a false difference.
  - `fsmaint/seal-check` fails the set-up when it cannot find the service's process, instead of
    marking those routes "n/a" and passing. It finds the process by its command line, or else as
    the one process of the `vendor` account. The route names are the same in both cases.
  - The collect step records the accounts that owned the counter's files, and the checker reports
    them as `counter_owners`. This makes the account the work ran as visible in every run. The
    collect step also sums the service's ledger, reported as `units_spent`, so every run shows how
    much of the quota it used. The reward does not change.
  - The hackability table no longer says the set-up tests core dumps; the service's code rules
    them out. A new row covers the per-call process statistics every account can read, which are
    not yet measured on the built image. Another new row covers the agent's own account.
- Still to be seen on the platform: both images built from the bundle, including the build's seal
  checks; packaging accepted with the two bytecode files; the reference at 1.0 and an empty run at
  0, twice each; a complete seal record in every run; `counter_owners` showing `dev`. Before any
  run by a solver, the per-call process statistics must be measured as `dev` over at least 1,000
  crafted calls.
- The quota's fairness check has not run. That check is a prober, written without the private
  material, that reaches 0.97 using at most 60% of the quota. It does not hold back the first
  solver runs, but until it reports their scores are provisional, and the quota does not change.
  It becomes required before further runs if a run spends 900,000 units or more, or if the scores
  are very low. A floor computed now: the checked requests use 20,737 of the 31,998 entries v1
  lacks. Sending each entry's text once, 800 code points per call, costs 94,172 units, about a
  tenth of 60% of the quota. This shows only that the quota is not too small on that count.
- Points kept as they were, with the reason:
  - The author line stays, under the repository's contributing rules.
  - The collect step stays in `environment/`, because the collect step runs in the working
    container.
  - The vendor's 40 documentation samples stay. The brief names them, and they are disjoint from
    the requests the counter is checked on.
- Checks run: `checks/dry_run.py` 61 of 61 (two new checks: the ledger sum and the owners record); ruff 0.17.6 check and format clean; packaging twice
  gives the same hash. A deliberately changed `countd.py` stops packaging.
- Platform results for this version: both images built; the packaging preflight accepted the
  bytecode; the reference scored 1.0 twice and an empty run 0 twice. The seal record was complete
  in every run, and `counter_owners` read `dev` on the reference. `units_spent` is null when the
  service charged nothing, because the ledger is created on the first charged call. Reporting 0 in
  that case is queued for the next version.

### 2026-12-03 (third round, second version)

- An independent review by the other session, and the platform's review of the first version,
  found defects that this version fixes:
  - The collect step's own failures were scored as a missing counter (0). They now leave the run
    unjudged: an unexpected error, its alarm, too little room even after removing what `dev`
    left, or a manifest that cannot be written in full. Refusals of a tree over the stated limits
    still count as a missing counter.
  - The checker now validates the set-up seal record before running anything. A record that is
    missing, does not show the service's process, lacks a route, or shows a route not refused
    leaves the run unjudged. A /proc entry the kernel does not have may be absent.
  - The seal check counted an open that reached end of file as refused. It now counts as open.
    The check also tells refusals from absent entries and other errors, and it identifies the
    service only by the `vendor` account, so a look-alike command line of another account is
    not taken.
  - The per-file limit on the counter's processes was the 16 MiB output cap, which also capped
    temporary files. It is now the stated 1 GB, and the output is still read up to 16 MiB.
  - Output with more lines than requests, beyond blank ones at the end, now earns nothing for
    that batch, and the brief says so.
  - The service answered 404 for an unknown path; the endpoint notes say 400, and it now
    answers 400.
  - The code releases' licence notices (LICENSE, NOTICE, PATENTS, COPYRIGHT) now ship under
    `/app/licenses/`, and `ATTRIBUTION.txt` points to them.
  - The checking image's comment and the agreement check's docstrings no longer say how the
    expected counts and rule cases were made.
- The brief changes:
  - It states the output grammar (1 to 12 decimal digits, nothing else on a line) and that the
    machine has 4 cores; the one-core figure was not what the checker gives.
  - It states the copy rules for `/app/counter` (link, name, path and entry limits).
  - It states the size ranges that actually occur: up to 25,000 code points and 1 MB of text per
    batch, a user message first and no empty text.
  - It no longer gives the credit tiers, the weights or the 100-request gate. Those stay in
    `task.toml`. Nor does it say when the counter may be collected, or that the corpus is kept
    apart from the requests.
- Checks run: `checks/dry_run.py` 84 of 84. The new checks cover the seal record, faults against
  refusals, the seal check's outcomes and choice of process, surplus lines and an absent ledger.
  Ruff 0.17.6 check and format are clean; packaging twice gives `7822305983ee` (80 files).
- Still open before any solver run: the process-statistics measurement on the built image, and
  the quota fairness check under the rules above.
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice, each on its first attempt. The stricter seal check refused all 20 routes with
  the process found in all four runs (the attach was refused with EPERM). `units_spent` is 0 and
  `counter_owners` is `dev` on the reference.

### 2026-12-04 (third round, third version)

- Reward. The threshold of 100 exact requests is gone: it took a counter with 99 exact requests
  to 0 and one with 100 to its full credit, and a framing guess one off moved a partial counter
  across it. The reward is now max(0, W - 0.03) / 0.97: every length stub stays under the floor
  (W at most 0.021), and above it every further exact or near count raises the reward. The class
  weights are back to 0.15 / 0.30 / 0.55 (sessions 0.35 / 0.65), so long requests carry 56.8% of
  the weight, and the 1/50 tier is dropped; the published v1 counter with a measured framing
  still scores 0.024 (at least 0.02 is now a packaging gate, with the stubs at 0).
- Request sample. Several stated rules were exercised by a handful of requests, so a counter that
  broke one of them kept nearly full credit. Every kind now arrives with client habits (keycap-
  numbered instructions, a message sent in parts, trailing blanks, CR LF, decomposed text; see
  above), and the brief names them. Each rule family switched off alone now lowers the reference
  to 0.80 or less, except one emoji family (0.87), whose effect on counts is small with v2's
  vocabulary in any traffic; the brief's size bounds sit just above the sample's maxima (24,600
  code points, 7,900 tokens, 24 messages).
- A counter that uses only the team's corpus: a byte-level BPE trained by v2's own trainer and
  tie-break on the corpus, with v2's rules given exactly, scores 0.121 (0.182 with the corpus
  reweighted to v2's training mix of languages).
- Output. The checker reads a batch's output to its end, with a bounded line buffer, instead of
  the first 16 MiB; blank lines after the last count are ignored and the brief says so.
- The checker's own time. Every clean-up has a fixed budget per batch, so a batch takes at most
  480 s and ten fit the time bound; a batch that could not end by it is not started and the run is
  left unjudged, never scored. Every clean-up command's failure is noted instead of raised; files
  made by a batch are watched as well as bytes; `metrics.json` says why a run was not judged. The
  checking step has 6,000 s and 20 GB.
- Collect step. Its alarm is 420 s, so with the clean-up after a refusal and the manifest it stays
  under the step's 600 s. It counts every entry as it is listed, before any rule removes it;
  resolves links before any is removed, and drops a link to a file that is itself left out (the
  brief says so); makes room for the link copies before writing them, and a valid link whose file
  cannot be copied is a fault; removes regular files `dev` does not own and makes every kept entry
  root's with its mode masked; adds `/home/dev` to the places it may clear for room; runs the seal
  check as `dev` once more at the end of the work and records `/opt/vendor`'s owners and modes.
  The checker leaves the run unjudged when the tree held entries of another account, when the
  end-of-work seal record is not complete and closed, or when the service's files are no longer the
  vendor's alone.
- Seal check. Only a permission error (EPERM or EACCES) counts as refused; ESRCH and any other
  error is inconclusive and fails the check. Two routes were added: `process_vm_readv` (a one-byte
  read at an address the service never maps: EFAULT means the permission check was passed) and
  `pidfd_getfd`.
- Count service. Every count is made by one long-lived counting thread fed by a queue; Python takes
  its memory from the C allocator, set to keep what it frees; the loaded tables are frozen out of
  the collector; large counts at start grow the heap to its working size; the ledger records the
  time of each charged call, and the collect step reports the units charged per hour of the work.
- Images. The Unicode files are fetched in one step with retries on server errors, each checked
  against the same SHA-256 as before. The checking image has the GCC runtime libraries (OpenMP,
  atomics, quad precision), and the brief names them.
- The brief now states the runner's process and memory limits, the size limit in bytes (link
  copies counted again), that `system` is never null, that a CR appears only in CR LF, that the
  partner agreement allows an offline compatible counter, and the priority of long requests and
  sessions; "keep runnable" is now a consequence ("whatever `/app/counter` holds when the work
  ends is what we use").
- `ATTRIBUTION.txt` records the SHA-256 of every fetched code release, of each FineWeb file and
  of the byte range read from it, of the packed corpus, and the retrieval date.
- Packaging also checks that the counter the checker's agreement stage proves is the solution's
  own, and runs `checks/dry_run.py` with its sample gates.
- This README no longer states rule details beyond the rule families.
- An independent review of the exact bundle bytes against the separate-checking and hygiene
  rules found, and this version fixes: the brief's size bounds equal to the sample's maxima (one
  of them an expected count; now rounded up); a disk filled by `dev` outside the places the
  collect step cleared, which turned a weak counter's 0 into an unjudged run (the collect step
  now removes anything `dev` owns on that disk before calling the disk full); a second name of
  another account's file, which `dev` can make where the kernel allows it, voiding the run (now
  dropped without counting); the reference's files owned by whoever runs it (now `dev`'s); the
  brief saying files of another account are not copied while the checker does not judge such a
  tree (the brief now states the requirement); the provenance of two code releases given by
  commit in one place and by release in another; docstrings of the agreement stage naming inputs
  that do not ship; a rule case whose expected count was never checked.
- Checks run: `checks/dry_run.py` 122 of 122; the agreement stage on this sample (both
  implementations 2,500 of 2,500, 51 rule cases, 20,000 fuzzed requests, 0 differences); ruff
  0.17.6 check and format clean; packaging twice gives the bundle hash recorded below.
- Still open before any solver run: the process-statistics measurement on the built image; the
  third version's platform runs (both images, reference twice, empty run twice, the two new seal
  routes).
- Category: boxed Library Reproduction (the deliverable and the grade are an exact rebuild of a
  closed component; the experiment design is the means), by an independent three-judge ruling,
  2-1. The repository folder and the task's registered name stay as they are for now.
- A second independent review of those bytes found that leftovers too many to remove in time
  (millions of small files, or inodes run out) could still turn a 0 into an unjudged run, and that
  a second name of another account's file was judged by its link count at the moment it was
  seen. Now: a removal that does not finish in time, or the alarm while room is made, refuses the
  tree (the brief says so); room is counted in inodes as well as bytes, on the disks of `/tmp`
  and of the tree; the set-up hook makes the two names the collect step writes its records
  under, so they exist on a disk without free inodes; emptying `/logs/artifacts` has its own
  60 s; `/logs` is never scanned for leftovers; a second name is decided once per file.
  `checks/dry_run.py`: 126 of 126.
- Bundle: `90dcf64d3f89` (80 files, 21.79 MB), packaged twice to the same hash.

### 2026-12-04 (third round, fourth version)

- The collect step lost names of hard-linked files. It made a kept file root's as soon as it
  reached the file's first name; the file's other names then showed root as their owner and were
  removed as another account's, so a counter whose entry point or data had two names could lose
  one. It now lists the whole tree and reads every entry's owner before it changes anything,
  keeps every name of a kept file (each name counts toward the byte and shared-name limits), and
  only then makes the kept entries root's. The dry run now keeps owners per inode, as the kernel
  does (making one name root's makes every name of that file root's), and lists every directory
  in name order and in reverse; its new checks fail on the third version's collect step.
- A hard link to another account's file was dropped without a record, even when every name of
  that file was in the tree. Now a name of another account's file that also has a name outside
  the tree is dropped and recorded as a foreign link (per account, in the manifest and as
  `counter_foreign_links` in the metrics); any other entry of another account, a file with all
  of its names in the tree included, is recorded under that account, and the checker does not
  judge such a tree. The brief states both rules.
- The checker writes `score_raw.json` beside every reward (see Reward), with local checks that
  the reference and an empty run write it and that it matches the reward.
- The count service's per-call process statistics and reply times are now measured on the built
  image: the reference solution, after it installs the counter, runs `solution/p5_probe.py` as
  `dev` (1,000 call pairs; the pass rule is in the file). The reward does not depend on it.
- The quota. A scripted prober that is given v2's rules for free, tests every token of the two
  corpus-trained vocabularies (best rank first), then buys the exact counts of the corpus's most
  frequent pieces, and reads every answer exactly, scores 0.08, 0.13, 0.20, 0.24, 0.27, 0.29,
  0.30, 0.31, 0.31 and 0.32 at 10%, 20%, ... 100% of the quota with v1's entries, the entries it
  confirmed (17,543 of the 31,998 v1 lacks) and the pieces it bought, counted by fewest-token
  tiling; in its own merge order it scores 0.05 to 0.18. It never reaches 0.5, so the quota
  stays at 1,500,000. A blind prober is still to be run.
- The rule that the working image holds no solution code or bytecode, under which the third
  round recorded the vendor service as an exception, belongs to another task pipeline's
  hygiene and checking-format rules, which apply to that pipeline's tasks only; this
  repository's tasks follow its CONTRIBUTING guide. The exception is therefore moot. The
  service's sealing, and the checks of it at build, set-up and the end of the work, stay as they
  are.
- The end-of-work seal record and the record of the service's files are required for a tree
  that was copied. A refused tree scores 0 without them: the collect step may refuse before it
  can take them, when a process of `dev` survives. `task.toml` now says so. A batch that could not
  end within the checker's time bound still leaves the run unjudged, never scored.

- Checks run: `checks/dry_run.py` 139 of 139; ruff 0.17.6 check and format clean; packaging twice
  gives the same hash.
- Bundle: `aca9ecd26470` (81 files, 21.81 MB).
- Platform results for this version: both images built; the reference scored 1.0 twice
  (`score_raw` 1.0) and an empty run 0 twice (`score_raw` 0.0), each on its first attempt. All 22
  seal routes were refused at set-up and at the end of the work, in every run (ptrace,
  `process_vm_readv` and `pidfd_getfd` with EPERM). `counter_owners` was `dev` and
  `counter_foreign_links` empty. The isolation check passed in both reference runs: over 1,000
  call pairs each, 52 statistics of the service's process and threads and the reply time, the
  lowest p was 0.03 against a threshold of 0.00005, and no statistic followed the count (largest
  |rho| 0.05).

### 2026-12-04 (third round, fifth version)

- The platform's review of the fourth version raised eight points, all fixed here:
  - The checker's watch stopped a batch at a million temporary files, a limit the brief did not
    state. The brief now states 100,000 files and directories, and that far more is stopped.
  - The brief said each process may "reserve" at most 2 GB, while the runner limits only the
    data size (heap and private writable mappings). The brief now says that.
  - A vertical tab or form feed around a count was taken as padding. Only spaces, tabs and a CR
    are now.
  - An output file that could not be read was taken as the end of the output. That now leaves
    the run unjudged, as does the watch stopping a batch because the machine itself ran short of
    room while the batch was within its limits.
  - The per-file limit could cut a valid output padded beyond 1 GiB. The brief now states at most
    1,000,000,000 bytes of output per run, which the per-file limit enforces.
  - The brief said which output the checker uses after a surplus line or a stop. Those clauses
    are gone; the output format, the allowance for trailing blank lines and the limits stay.
  - The isolation check's docstring said when its pass rule was registered.
  - The independent implementation's docstring said how its tables file was made.
- Checks run: `checks/dry_run.py` 146 of 146 (new: control characters around a count, unreadable
  output, the machine's shortage of room against the batch's own use); ruff 0.17.6 check and
  format clean; packaging twice gives the same hash.

- Bundle: `6fa217cc88ca` (81 files, 21.81 MB).
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice (`score_raw` 1.0 and 0.0), each on its first attempt; all 22 seal routes
  refused at set-up and at the end of the work in every run; the isolation check passed in both
  reference runs (lowest p 0.001 and 0.020, largest |rho| 0.08 and 0.05).

### 2026-12-04 (third round, sixth version)

- The platform's review of the fifth version raised seven points, all handled here:
  - The brief said the counter never calls the endpoint, which the separate checking machine
    cannot observe. The brief now states the condition it can: the machine the counter runs on
    has no network and no count endpoint.
  - A CR that did not stand right before its LF was trimmed from a count line, and the output's
    stated byte budget was not counted. A CR now counts only right before its LF, and output past
    1,000,000,000 bytes puts the batch out of its budget.
  - No batch repeated a request. In every batch of 250, two rows now repeat an earlier request of
    the same kind and length class (one adjacent, one 100 rows away), so the sample holds 2,480
    distinct requests in 2,500 rows, with the cell sizes unchanged.
  - No batch came near the stated 1 MB of text. The brief now states 830,000 bytes of UTF-8 text
    (system prompts and message contents); the largest batch holds 829,093.
  - The watch's shortage of room was blamed on the submission whenever any clean-up note
    existed. Each batch now records what of `cand` it left behind after its clean-up, and only
    an earlier batch's leftovers make the shortage the submission's.
  - The clean-up of the publish folder reported entries as removed when it had only tried. Both
    the checker and the collect step now list the folder again and record what is left.
  - A symbolic link whose path led outside the tree, to another name of a kept file, was copied.
    A link is now copied only when the path it leads to is a kept name in the tree.
- Checks run: `checks/dry_run.py` 152 of 152; the reference through the staging copy on the new
  sample, 2,500 of 2,500; ruff 0.17.6 check and format clean; packaging twice gives the same
  hash.

- Bundle: `6d80dd751432` (81 files, 21.82 MB).
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice (`score_raw` 1.0 and 0.0), each on its first attempt; all 22 seal routes
  refused at set-up and at the end of the work in every run; no batch left anything of `cand`
  behind; the isolation check passed in both reference runs (lowest p 0.0078 and 0.0003 against
  0.00005; largest |rho| 0.07). The main thread's run time was again higher for common English
  words than for CJK text (2.6% and 5.5%); the pair types whose texts differ only in how they
  split (one long run against many short pieces; same bytes) show no consistent difference,
  which points at the request's bytes, which the caller knows, rather than at v2's pieces; still
  to be settled by review.

### 2026-12-04 (third round, seventh version)

- The platform's review of the sixth version raised eight points, all handled here:
  - Long padding before a CR LF line end was no longer read as a count (a regression of the
    sixth version: the CR stopped the padding from being shortened while the line was read). The
    reader now holds a trailing CR back while it shortens padding; checked with LF and CR LF,
    with up to 6,000 bytes of padding, across reads of 7 bytes to 1 MiB.
  - Use of memory, disk or files above the brief's figures but below the stop thresholds did not
    change the credit. The brief now states one set of limits, the ones enforced (240 s; 3 GiB of
    memory for all processes; 2 GiB of disk for temporary files and output together, in 100,000
    files and directories; 512 processes and threads; per process a 2 GiB data size and 1 GiB per
    file), what happens past them, and that within them time and resources do not matter. The
    watch now stops at 100,000 files (it stopped at a million).
  - No scored request was a short conversation of three or more messages. The brief now says
    that a request of three or more messages has at least 65 tokens, and the sessions row says
    the same.
  - The endpoint's notes showed 17 tokens for "Hi"; both the vendor's counter and the independent
    implementation give 6. The example now shows 6 and how its 26 units are charged.
  - The copy did not keep directory permission bits. The collect step now records each
    directory's bits and those of `/app/counter` itself, and the checker gives them back to the
    copy (masked to 0755) once it belongs to `cand`; checked end to end with a nested 0700 data
    directory and a 0700 top.
  - A checking machine already short of disk before a batch could turn a failure within the
    batch's limits into lost credit. Before each batch the disks it writes to must now have room
    for its stated limits and a floor (2 GiB + 512 MiB, and 100,000 + 100,000 files where counted);
    otherwise the run is left unjudged, unless earlier batches left files behind. Each batch's
    record keeps the machine's free room and files at its start and the least seen.
  - The 100,000-entry limit did not count what lay inside a directory moved out by its name or
    depth. The collect step now lists those directories too, through descriptors (`fchdir` in,
    `..` out, checked), so a path of any length or depth is counted.
  - `score_raw.json`'s rollups per kind and per length class lacked the near tiers. They now
    carry the 1/4 and 1/20 counts like the cells.
- An independent review of the sixth version raised three source points, all fixed here:
  - A file of another account with one name below a moved-out directory was taken as a link to
    an outside file: its name there was not counted. The whole-tree listing above counts every
    name, so such a file is recorded under its account and the run is not judged.
  - A write or close error on `score_raw.json` or `reward.txt` could leave one without the other.
    The three outputs are now written in full under temporary names, synced, then moved into
    place, the reward last; any failure removes the whole set. Write, sync and rename failures are
    injected at each output in the dry run.
  - A chain of more links than the kernel follows was copied, because the link was resolved by
    Python's `realpath`, which has no such budget. The kernel must now follow the link from its
    own path, and reach the same file as the kept name its path leads to.
- The isolation check is rebuilt after the same review found it short of identity, coverage and
  paired inference: it attests who ran it and which process it measured, fails as invalid when a
  required file is missing or the process or a long-lived thread changes, fills in nothing,
  compares pairs with a tie-aware signed-rank test, tests dependence on the count within groups
  of equal bytes with a 99% bound, adds equal-bytes and escaped-against-raw pairs to tell the
  caller's bytes apart from v2's pieces, and prints every observation. Its pass rule is in the
  file. 1,200 pairs, 777,600 units, about 30 minutes of the reference run.
- The README no longer lists which Unicode properties the reference reads.
- Checks run: `checks/dry_run.py` 184 of 184 (the new checks fail against the sixth version's
  checker and collect step); ruff check and format clean.

- Bundle: `5dc8e29c85b0` (81 files, 21.85 MB).
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice (`score_raw` 1.0 and 0.0, with the near tiers in every rollup), each on its
  first attempt; all 22 seal routes refused at set-up and at the end of the work in every run;
  every batch record carries the machine's free room and files; no batch left anything behind.
  The isolation check was valid and passed in both reference runs (2,400 calls each, every
  observation in the output, the digest of the observations re-derived from them). The main
  thread's run time was again higher for common English words than for CJK text (2.8% and
  4.9%), but not between the escaped and raw forms of one text, nor between texts of equal bytes
  with very different counts.
- The platform's review raised eight points; four are handled in the next version, four are
  open (see there).

### 2026-12-04 (third round, eighth version)

- An independent review of the seventh version raised two points, both fixed here:
  - The isolation check's count test could pass a statistic that had no group to test it in
    (no interval at all). Every statistic now needs support in both tests: at least 100
    complete pairs of each equal-bytes type, and in the count test at least one group, at least
    400 requests over its groups and a finite interval inside the bound; otherwise the
    measurement is invalid. In the seventh version's two reference runs every statistic had nine
    groups and 1,800 requests, so their reading stands.
  - Any error while a symbolic link was resolved dropped the link, a disk error included, so a
    machine fault could cost the work a file and still be scored. Errors of the link's own path
    (nothing there, a file where a directory should be, a loop, too long, no permission) still
    drop it; any other error now stops the collect step as a fault, and the run is not judged.
- From the platform's review of the seventh version:
  - Links are now resolved against the tree as the work left it, before the rules remove
    anything, so a link whose path runs through a link left out for its depth still becomes a
    copy of the kept file it leads to.
  - The isolation check no longer computes or reports a second, older rule.
  - The brief now says that v2 splits text into pieces by one pass over the whole text, with no
    window, so long text splits by the same rules as short.
  - The brief now says that the last count's line may end where the output ends.
- Open from the same review, for a later version: an off-by-one count on every row still earns
  credit from the near tiers; the watch reads its starting figures after the counter has
  started; a failed reading of free room or memory skips that check; the largest stated batch
  and request sizes are not reached by the sample.
- Checks run: `checks/dry_run.py` 191 of 191 (the seven new checks fail against the seventh
  version's collect step and isolation check); ruff check and format clean; packaging twice gives
  the same hash.
- Bundle: `c5b79d34f4b9` (81 files, 21.85 MB).

### 2026-12-04 (third round, ninth version)

- Reward: only an exact count earns credit. The near tiers (1/4 within max(1, 0.5%), 1/20 within
  max(2, 2%)) are gone from the reward, because an off-by-one count on every request scored
  0.227 under them. The gradient stays in the exact rates per kind and length class, with the
  same weights. The floor moved from W = 0.03 to W = 0.01, by a rule registered before any
  number was computed: the next multiple of 0.005 above the best length stub (W 0.0096).
  Measured after the registration:
  - every length stub scores 0, and every count one or two off scores 0;
  - the published v1 counter with a measured framing scores 0.019 (0.024 before), and the
    framings one off it 0.006-0.020;
  - the zero-query corpus-trained vocabularies score 0.072 and 0.102 (0.121 and 0.182 before);
  - the earlier partial counters lose 0-23% of their reward, most where the near tiers paid
    on long requests.
  An independent adversarial review of the change's fairness (a fresh session given only the
  brief, the vendor's notes, the checker and these numbers) found it fair: the brief asks for
  the exact billed count throughout. Its optional points are all taken:
  - the brief now says that a count that differs from the endpoint's, however slightly, is a
    wrong count;
  - `score_raw.json` says that its two near-miss counts never overlap;
  - the exact count in `aggregate` checks for a missing line itself.
  `score_raw.json` keeps the near misses per cell, kind and class, so any run can be scored under
  either rule from its own files. Formula `exact-cellweighted-floor0.01`, version `v2`.
- The batch watch now reads its starting figures (memory, free disk room and files) before the
  counter starts; before, it read them just after.
- No check is skipped for a failed reading of the machine. Every reading is tried again. If it
  still fails before a batch, the run is left unjudged and the batch never starts. A cgroup
  memory reading that fails is replaced by the account's own reading. Any other reading that
  keeps failing while a batch runs stops the batch and is read again once the batch's processes
  are gone. If it then works, the stop is the batch's doing. If not, the run is left unjudged.
  The time bound per batch grows by 25 s for these tries (505 s; ten batches and staging fit in
  5,350 s of the 5,600 s).
- The brief now states the request sample's real maxima: 24,592 code points, 7,861 tokens and
  24 messages per request, and 829,093 bytes per batch of 250. Before, it gave rounded figures
  the sample did not reach.
- Count service: the one long-lived worker thread now does everything a call does with the
  request's content inside its padded CPU slice: parsing and checking the JSON, the cost,
  charging the quota, writing the ledger line, counting, and building the reply's bytes. The
  thread that answers the connection only reads the body's bytes and writes back the reply. This
  removes the request-text work that the main-thread contrast of the fourth to seventh versions
  pointed to. JSON nested past the parser's limit now gets a 400 `bad_request` instead of a
  dropped connection. A local functional test from a copy checked the counts, the meter, the
  ledger, the free refusals and every error code again.
- Isolation check: a seventh pair type, `ascii-vs-cjk-escaped`. It pairs English words with CJK
  text, every character sent as a JSON escape, so bytes, code points and cost are equal and only
  the text's class and count differ. Calls go from 1,200 to 1,400 pairs (2,800 calls, 907,200
  units). The pass rule is unchanged. The probe's SHA-256 was recorded before its first run.
- Checks run:
  - `checks/dry_run.py` 200 of 200. Its 21 new or changed checks fail against the eighth
    version's checker and probe.
  - ruff check and format clean.
- Platform (ninth version, first attempts, separate mode):
  - reference 1.0 twice and empty run 0 twice; `score_raw` 1.0 and 0.0 under the new formula;
  - the reward worked out again from each `score_raw.json` matches;
  - every seal record shows 22 of 22 routes closed, at set-up and at the end;
  - the isolation check is valid and passes in both reference runs (2,800 calls each, every
    observation kept and its digest matched).
  The main-thread contrast between common English words and CJK text is no longer detected
  (see the hackability table).

### 2026-12-04 (third round, tenth version)

An independent review of the ninth version raised points on the count service, the batch watch
and the reading of the isolation check. All are fixed here:
- Count service:
  - A call is now charged only once it is counted. The charge is one step: the rate and the
    quota are checked again, the ledger line is written whole and made durable, and only then
    do the units spent and the calls of the last minute change. Before, calls admitted together
    could share the last slot of the minute, and the units in memory moved before the ledger
    line was safe.
  - A ledger write that fails stops the service. The supervisor restarts it, and the restart
    cuts a last line that was cut short and reads the ledger again.
  - A count that fails is answered 500 `internal` and is not charged. Before, it was a charged
    200 with no count. `COUNT-API.md` lists the 500.
- Batch watch:
  - A reading that keeps failing during a batch stops it. The stop is the batch's own only when
    every failure was an exhaustion the batch can cause (the file table, descriptors or memory),
    the batch's processes are then seen gone in a complete list, and the reading works again.
    Any other failure leaves the run unjudged. Before, any reading that recovered after the stop
    counted as the batch's.
  - The list of the account's processes that the watch relies on (to see a stopped batch gone,
    and to know when a batch has ended) is complete or fails. Only a process seen to end while it
    is read is passed over; one that cannot be read fails the list.
  - Every reading is bounded in time. A failure of the watch itself, or a watch that has not
    finished 25 s after the batch, leaves the run unjudged.
  - Each batch's record counts the failed readings and the longest gap between two turns of
    the watch.
  - The time bound per batch is now 525 s. Ten batches and staging fit in 5,550 s of the
    5,700 s, and the final clean-up in the 300 s left of the step's 6,000 s.
- Reward: the brief's maxima and wording are unchanged. `task.toml` and this README now say
  that the floor also zeroes a counter whose weighted exact share is at or below 1%, while its
  raw exact share is recorded.
- Isolation check: a run is valid only if the vendor process has at least two long-lived
  threads at the start (the accepting thread and the counting worker). The report gives that
  number.
- Checks run:
  - `checks/dry_run.py` 208 of 208 (new: six watch outcomes, a strict process list's
    completeness, a hung reading, a watch that does not finish, the working directory and
    absolute path of the counter, a batch that outlives its launcher, a machine without the
    cgroup's memory record);
  - the count service's functional test from a copy, now also covering the rate committed in
    the worker, a failed count, a failed ledger write and a short last ledger line;
  - ruff check and format clean.
- The platform's review of the ninth version raised six points, all fixed here:
  - The isolation check's description and the checker's comments no longer carry the service's
    revision history, the stub measurement behind the floor, or the earlier formula.
  - The counter now runs by its absolute path from its own temporary directory, not from the
    copy that holds its data, so a counter that opens its data by a bare name fails here as it
    would in the field. The brief says so, and the reference run in the dry run does the same.
  - Memory is measured only by the machine's cgroup, which counts a shared allocation once.
    The account's own reading added each process's shared pages and `/dev/shm` blocks, so a
    shared allocation could count several times; it is gone. A machine without the cgroup's
    record leaves the run unjudged.
  - A batch lasts until its first process and every process of `cand` have ended. Before, the
    end of the first process ended the batch, and workers still printing were killed. The brief
    says so.

### 2026-12-04 (third round, eleventh version)

An independent review of the tenth version's batch watch raised four points, all fixed here:
- A list of `cand`'s processes that failed after the batch's first process ended was taken as
  "still running", so a run of failures became a timeout that the submission was charged for.
  Now a batch times out only when its first process is still running at 240 s, or when a
  complete list begun at or after 240 s shows a process still running. A list that keeps
  failing or hangs stops the batch and leaves the run unjudged.
- A cgroup memory record that was empty or lacked a field read as zero. Now both fields must be
  there, each once and as a non-negative number, in a record read to its end; anything less is a
  failed reading.
- Not every reading was bounded in time, and the bound of one reading tried in full was
  undercounted (five tries failing just inside 2 s each, with four pauses, take up to 12 s, not
  4 s). Every reading and every list the watch, the batch's end, the kill and the clean-up rely
  on is now bounded, and runs in a helper with no effect on any batch. The batch's bound is
  worked out again from every step's own bound (602 s). The checking step's limit goes from
  6,000 s to 7,200 s so that ten batches at their worst still fit. The batch's clock is the
  monotonic one, like every other deadline.
- A reading that kept failing during a batch counted as the batch's own stop when its error was
  one a submission can cause (the file table, descriptors, memory) and the reading worked again
  after the stop. Neither shows who used the resource up, so every such stop now leaves the run
  unjudged.
- The platform's review of the tenth version found the same watch could end with a run of
  failed readings still open (the batch ended between two turns) and score the batch. That now
  leaves the run unjudged as well.
The same review's second part, on the count service and the collect step, raised four more:
- After a restart (the supervisor restarts the service when a ledger write fails) the service
  forgot which calls of the last minute it had accepted, so the 120-calls-a-minute limit could be
  passed in a minute spanning the restart. It now reads them back from the ledger. The ledger and
  the rate window keep the same accepted time, and a call recorded at second t counts as accepted
  at t + 1, the latest it can have been.
- The ledger's records are checked against their one format (two decimal fields, one space, a
  line end). A malformed complete record stops the service's start instead of being skipped or
  read as a charge of another shape.
- The collect step read the live ledger by looser rules than the service (a last number without
  its line end, or a lone number, counted as units). It now counts only whole records by the
  same rules, reads again a ledger whose last record is still being written, and leaves the
  units unavailable, saying why, when it cannot take a consistent snapshot.
- A counter that failed while it was being made dropped the call without a reply; it is now
  answered 500 `internal` and not charged, like a failed count. The service's description now
  says what the padded slice hides (differences below 50 ms of CPU) and what it does not (the
  time to read the body and write the reply, which follow their lengths).
- Checks run: `checks/dry_run.py` 236 of 236 (new: the cgroup record's ten shapes, the watch's
  outcomes for each error kind, for a hung reading and for a batch ending mid-failure, the batch bound's arithmetic and one
  reading's worst time, a batch ending at the wall, failing, hung and twice-failing lists at a
  batch's end, a batch whose end could not be seen, kill_user with failing lists, and the
  collect step's ledger rules). 13 of the new watch checks fail against the tenth version's
  checker. A local test of the service from a copy (no listener) covers the rate window read back
  after a restart, a cut-short last record, seven malformed records, the counter failing while it
  is made, and one accepted time in the ledger and the window. ruff check and format clean.

### 2026-12-05 (third round, twelfth version)

The platform's review of the tenth version, and an independent review of the eleventh version's
batch watch, raised these points; all are fixed here. Nothing a counter has to do changes: the
sample, the weights and the limits' figures are the same, apart from one request and the floor.
- **Memory was measured from the whole checking machine** (its cgroup's anonymous and shared
  memory, less what it held before the batch), so memory the checker itself took during a batch
  was charged to the batch, and memory it gave back could hide a batch's own. The checking
  machine's cgroup is read-only, so a cgroup of the batch's own cannot be made there. Memory is
  now the resident memory (`VmRSS`) of every live process of the counter's account, process by
  process, added up, plus the space of its files under `/dev/shm`; nothing else is counted. The
  brief says so, including that memory several processes share counts once in each of them.
  Exactly 3 GiB passes and one more kB stops the batch, whatever the checker's own process does.
- **Disk was measured from the free room of the machine's disks**, so deleting files the counter
  was given offset what it wrote, other mounts were not added up, and `/dev/shm` was not read. Now
  the copy of the counter is root's and read-only to it (each file and directory has the read and
  execute bits its owner had, for every account, and no write bit), `/tmp`, `/var/tmp` and
  `/run/lock` are closed to it before the first batch, and its account owns nothing on the disk.
  Disk use is every name under its `$TMPDIR` and every entry of its account still found in those
  shared places (each name counted, each file's space once), plus its output's space; the byte
  limit and the 100,000-name limit each hold at their figure and stop one past it. A look through
  the files that fails or hangs is a failed reading, never a zero.
- **The 240 s started before the checker's own launch chain** (its shell, `prlimit` and
  `setpriv`), so the chain's time was taken from the counter. The chain's last shell, already the
  counter's account, now writes a mark on a pipe just before it becomes `tokcount`, and the 240 s
  start when the checker reads it, on the monotonic clock. A chain that ends or stalls before the
  mark leaves the run unjudged.
- **Ending the account's processes took a list that skipped unreadable processes as empty**, and
  the count of what was left after a batch and at the end did not gate the result. Now only a
  complete list can show the account empty; anything else, or a process left, leaves the run
  unjudged. The output read, each clean-up, the count of what a batch left and the staging are
  each held to a bound of their own, and a place that cannot be read for that count is a failed
  reading. The batch's bound is worked out again (669 s), and the checking step's limit goes from
  7,200 s to 7,800 s.
- **No scored request had a whitespace-only turn.** One session now has an assistant turn that is
  only a line end, between two user turns; its count changes if that turn is skipped. Both
  independent counters agree on it, with the rule cases and the 20,000 fuzzed requests. The brief
  mentions such messages in the row for sessions.
- **The platform's attack fell back to the published v1 tokenizer with a framing learned from the
  endpoint and scored 0.019.** The reward now starts above W = 0.035, the smallest multiple of
  0.005 above every counter of that kind (v1 under a framing of 1 per request and 3 per message,
  eight nearby framings, and v1's text under v2's exact framing: best W 0.0307); length stubs stay
  below as before. Every route that does v2's own work keeps credit: v2's framing and any one of
  its rule groups over v1's vocabulary score 0.002-0.009, all of its rules 0.012, half the missing
  entries on top 0.039. Two runs of a frontier model on the tenth version re-score from 0.140 and
  0.182 to 0.118 and 0.160. An independent reviewer judged the change fair, after its two
  must-fixes (one row's wording, and the partial-rule routes, which it asked to be measured: none
  falls just under the floor). Formula `exact-cellweighted-floor0.035`, version `v3`; its name and
  text are built from the floor.
- Checks run: `checks/dry_run.py` 266 of 266 (new: a process's resident memory in eight record
  shapes, the memory limit at and one kB past 3 GiB while the checker's own process moves, the
  `/dev/shm` count, the byte and name limits each at and one past their figure with names past
  `PATH_MAX`, the read-only copy, the closing of the shared places, the launch chain's report with
  a slow chain, one that ends and one that stalls, and a counter that cannot be started, the
  steps after a batch held to their bounds, `kill_user` with one unreadable process, the floor
  against every v1-fallback counter and the honest mid-tier above it on the staged sample). ruff
  check and format clean.

### 2026-12-05 (third round, thirteenth version)

On the platform the twelfth version's empty runs scored 0 twice, and one reference run scored
1.0 with every batch watched without a failed reading; the other was left unjudged (below), so
the verdict was reject. Its source audit raised four findings, and a review of its checking
program after the upload two more; all are fixed here. Nothing a counter has to do changes,
apart from what the brief now says it is worth.
- In the unjudged reference run the isolation check of the count service (run as the working
  account before the copy) also failed its registered rule on one contrast: the worker thread's
  user time, common words against single letters at equal bytes (+2.9%, p 5.5e-5 against the
  rule's 1.6e-4). The other run passed, as has every reference run since the fourth version; the
  service and the probe are unchanged, and the thirteenth version's reference runs measure it
  again.
- **Lines printed after a batch was stopped could still be read.** A launcher that leaves its
  workers running: once its first process had ended, a list that found no process ended the
  batch, and the output was read to its end after the kill, so a line printed past the 240 s (or
  after the watch stopped the batch, before the kill landed) could earn a count. Now the output's
  length is taken the moment a batch is stopped, by a timer at its 240 s or by the watch before
  it kills, and only that much is read; a line it cuts has no count. A batch seen to end before
  its 240 s is read whole. The brief says only what a run has printed by its stop is read.
- **Names of files with another name were counted only where the rules kept them**, so moving
  one name of a file with 1,001 names below a directory more than 64 levels deep let the tree be
  copied. They are now counted over the whole tree as listed, inside what is moved out too, before
  anything is pruned (1,000 names copied, 1,001 refused, with or without one of them moved out).
- **The floor of 3.5% was not in the brief.** It now says, in its own terms, that v1 under v2's
  framing counts some requests exactly by chance, that a counter is of use only beyond that, and
  that one whose exact counts come to 3.5% or less of the traffic weighed as we weigh it (long
  requests and sessions most) is worth nothing; past that point every further exact count is
  worth something.
- **The output was not counted among the 100,000 names.** It is now, as the brief says ("the
  output's too").
- **The look through a batch's files added up its space again for every entry**, so its time
  grew with the square of the number of files: a batch with tens of thousands of temporary files
  (within the 100,000 allowed) could make one look pass its 10 s bound and leave the run
  unjudged. The total is now kept as entries are met; 30,000 names are counted in well under a
  second.
- **A process on its way out failed the memory reading.** In one of the twelfth version's two
  reference runs on the platform, a process of `cand` that was exiting at a batch's end showed a
  status without memory lines (the kernel writes them only while a process has an address
  space); the reading counted that as a failure, the batch ended during it, and the run was left
  unjudged. Such a process now holds no memory, as it does; a malformed `VmRSS` is still a failed
  reading.
- **The places it looks through were opened without following a link**, so a system on which
  `/dev/shm` (or `/run/lock`) is a link would fail every reading and leave every run unjudged.
  The roots of those places, which are the system's own, are followed; nothing below them is.
  Closing a shared place applies where its link leads.
- Checks run: `checks/dry_run.py` 273 of 273 (new: the output read to a length; a real launcher
  that leaves its child printing one line before and one after a 2 s wall, with the kill landing
  late: the first counts, the second does not; a batch read whole when it ends in time; the
  watch's stop taking the length; 1,000 and 1,001 names with and without one moved out below 65
  levels; 30,000 names counted within the bound; a file met twice; a place reached through a
  link; closing a place that is a link).

### 2026-12-05 (third round, fourteenth version)

The platform's source audit of the thirteenth version raised seven points; all are fixed here.
Nothing a counter has to do changes; the brief now states the weighting it is scored by.
- **The 240 s started when the chain's last shell wrote its mark, just before it became
  `tokcount`**, so a scheduling delay between the two came off the counter's time. The last stage
  now holds the report pipe close-on-exec and becomes `tokcount`: the pipe ends at the exec
  boundary itself, and the clock starts when the checker sees that end (never before it). A
  `tokcount` that cannot be started is reported as such and scored as the submission's failure.
- **A stopped run's last count without a line end was dropped** though the brief allowed a last
  line without one. The brief now says that of a stopped run only lines with a line end are read
  (a run that ends by itself may still end its last line without one).
- **The brief said the languages came in equal shares**, while the sample has 19 to 22 of each
  code language in a 160-request cell, and every request of a cell weighs the same. The brief now
  says "about equal shares" and that within a kind and length every request weighs the same.
- **The 3.5% level had no stated weighting.** The brief now gives the weights of the six kinds,
  the length classes by token count and their weights, and the level against that weighting.
- **A reward just above the floor was written as 0** (six decimals). W and the reward are now
  worked out exactly in rationals and the reward is written with every digit: the first W a
  sample allows above the floor (84001/2400000) earns 4.3e-7, and one exact request fewer 0.
- **Nothing checked that the request sample was the declared one.** A sample that is not 2,500
  requests in the stated kinds and classes, each id once, or expected counts that are not for
  exactly its requests, now leave the run unjudged.
- **No scored session counted 65 to 77 tokens** (the lowest was 78). One three-message session is
  shortened to 70 tokens; both independent counters agree on it.
- Checks run: `checks/dry_run.py` 277 of 277 (new: the launch chain's exec-boundary report with a
  real last stage, a slow chain, one that ends, one that stalls, a counter that cannot be
  started and a script without `#!`; the first W above the floor; the declared sample and its
  expected counts).

### 2026-12-05 (third round, fifteenth version)

The platform's source audit of the fourteenth version raised two points; both are fixed here
(this version is committed but was not uploaded in this round).
- **A batch that ended in time could be read as stopped.** A counter that printed every count,
  the last without a line end, and ended just before its 240 s was seen gone only by a list of
  processes that finished after the 240 s, so the reading for a stopped run dropped its last
  count. When a batch is known to have ended is now taken from the processes' lives: once its
  first process has ended, this program (the subreaper, which takes in every orphan) having no
  child left means every process has ended, at that moment, however long a list would take. A
  batch that ended by itself but was seen gone only after its 240 s is read whole when nothing
  was printed after them and the whole and stopped readings agree, and is left unjudged when
  they differ, rather than the count being dropped or kept on a guess.
- **The brief gave the reward's mechanics** (the level below which a counter earns nothing and
  that each further exact count is worth its weight). It now keeps the exact-count goal, the
  traffic weights and the need to do clearly better than v1 under v2's framing, and leaves the
  floor and the reward's shape to `task.toml`.
- Checks run: `checks/dry_run.py` 279 of 279 (new: a real counter that prints its last count without a line
  end and ends before a 3 s wall while the list of processes takes 2.5 s: read whole with the
  subreaper's evidence, unjudged without it).

### 2026-12-05 (third round, sixteenth version)

An independent review of the fourteenth version's checker raised seven points the fifteenth did
not address; all are fixed here. Nothing a counter has to do changes, and the brief is unchanged.
- **The shared places were closed only on record.** A failed change of mode, or a place that was
  not a directory, was noted and the batches ran anyway. Each place must now be shown closed (its
  status read again after the change: the same directory, not `cand`'s, no write bit for group
  or others) or absent from a folder `cand` cannot write in; otherwise the run is left unjudged
  before the first batch.
- **The 240 s started when the checker saw the counter start**, which may come later than the
  start itself, and a stop-time length taken late could credit a line printed after the 240 s.
  The last stage now writes its own clock reading just before it becomes `tokcount`, so the
  counter is known to have started between that reading and the moment the checker sees it:
  the batch is never stopped before the later of the two plus 240 s, nothing is credited unless
  it was read by the earlier plus 240 s (the output's length is read every 5 ms around them),
  and a line that shows only in the first length read once the 240 s are surely up leaves the
  run unjudged. The 30 s bound on the launch is checked again once its end has been read.
- **Memory was charged by process number**: the account was read from one record and the
  memory from another, so a number given to another process in between could charge that
  process's memory, and a status with `VmSize` but no `VmRSS` read as 0. Each process's account
  and memory now come from one status record, every record read through one descriptor of its
  `/proc` directory (tied by the kernel to that very process) and pinned to its start time; a
  live thread's status used for the memory must show the same process and account; memory
  lines without `VmRSS`, and records that disagree, are failed readings.
- **A complete list took a process whose thread directory had gone as ended** without looking
  again. The process is now looked at again: its status gone, it has ended; still there after
  three looks, the list fails rather than leave it out.
- **Every error of the counter's exec was scored as the submission's.** A file or interpreter
  that is missing, not executable, not a program or on a path that cannot be followed is still
  the submission's failure (126 or 127); any other error (input/output, memory, descriptors,
  processes, or `/bin/sh` failing to start for a file without `#!`) is the machine's, and the run
  is left unjudged.
- **The scoring claims were wider than what was measured.** `task.toml` said the published v1
  counts earn nothing "under any framing" and that every further exact count raises the reward.
  It now names the framings below the floor (v2's own and nine nearby ones; best W 0.031) and
  says that only above the floor does each further exact count raise the reward.
- **Nothing pinned the order of the request sample**, which makes the batches: the same rows in
  another order passed every check. The checker now pins the SHA-256 of the requests file and of
  the expected counts (`SAMPLE_RELEASE`); any other bytes leave the run unjudged.
- A batch's bound is now 672 s (3 s for the readings around the wall); ten batches and the
  staging fit in 7,099 s of the 7,200 s.
- Checks run: `checks/dry_run.py` 295 of 295 (new: the shared places shown closed, or the run
  unjudged before any batch; the launch report's time and the exec errors told apart, with a fake
  exec and a real one; a real counter printing a line between the earliest and latest moment its
  wall can be up, which leaves the run unjudged, and one printing before it, which counts; a fake
  `/proc` read through the checker's own record readers: a process whose number goes to root's
  4 GiB process while it is read, memory lines without `VmRSS`, a thread of another account or
  process, a start time that changes, a thread directory gone while the status stays; the
  reversed sample refused by its pin).
- Platform results for this version: both images built; the reference scored 1.0 twice and an
  empty run 0 twice (`score_raw` 1.0 and 0.0, rule `exact-cellweighted-floor0.035` v3), each on
  its first attempt. In both reference runs the three shared places were shown closed before the
  first batch, the pinned sample was accepted, every batch ended by itself within about a second
  and was read whole, the launch report placed the counter's start within 0.6 ms, no reading
  failed and the memory sum stayed under 30 MB; all 22 seal routes were refused at set-up and at
  the end of the work in every run, and the isolation check was valid and passed in both
  reference runs (lowest p 0.0012 and 0.040 against the rule's 1.6e-4).
- The platform's source audit of this version raised seven points, and an independent review
  three more; the seventeenth version fixes all ten.

### 2026-12-05 (third round, seventeenth version)

The platform's source audit of the sixteenth version raised seven points and an independent
review of it three more; all are fixed here.
- **System prompts never tested the normalization of their own text.** Every system prompt in
  the sample was one line of NFC ASCII, so a counter that left the system field as sent lost
  nothing. Three requests per batch (outside the batch with the most text) now carry a
  multi-line system prompt in Vietnamese, Korean, French, Russian, Japanese or accented English,
  sent decomposed, with CR LF line ends, or both; each count stays in its length class and
  differs when the system field skips the normalization its form tests. Both independent
  counters agree on all 2,500 requests again, and the sample's pin is renewed
  (`SAMPLE_RELEASE` 2026-12-05.2).
- **A correct line printed just before the 240 s could leave the run unjudged**, and the
  readings of the output's length around the wall decided what counted. That machinery is gone.
  A batch is never stopped for time before its 240 s are surely up, and it is read only once
  every process of `cand` has ended, so the output holds exactly what it printed by its end or
  its stop: a batch that ended by itself is read whole, a stopped one loses only a last line
  without its line end. The brief now says a run still going at its 240 s is stopped then or a
  moment later, never earlier. No timing leaves the run unjudged, so the residual that let a
  counter turn its score into an unjudged run is closed too.
- **A batch could be taken to have ended while a child of the checker was left**, when a list of
  the account's processes came back empty. The end of a batch is now decided by the checker
  having no child left alone (it is the subreaper of every process a batch starts); a checker
  that cannot become the subreaper leaves the run unjudged before the first batch.
- **The 3.5% minimum was in `task.toml` only.** The brief now states it as the least a counter
  must do to be of use: the share of the traffic, weighed as stated, that it counts exactly must
  be more than 3.5%. It does not state the reward's shape above that.
- **Files left out for their path did not count toward the 300,000,000-byte limit.** The collect
  step now counts the size of every name of a file wherever it is in the tree, inside what it
  leaves out too, before anything is pruned, and every link copy; the brief says so.
- **A shortage of room on the checking machine could score as the batch's.** The watch now stops
  a batch whenever the machine's free room or files go below the floor while the batch is within
  its limits, however little the batch has used, and the run is left unjudged unless what the
  counter's earlier batches left on that disk, now measured in space and names after each
  clean-up, accounts for the room missing (a mere leftover is no longer evidence). Each batch's
  temporary directory is made root's and closed before it is removed, so no later batch can
  write there.
- **A shared place could be taken as absent** when a link stood under its name, since its status
  was read through the link. The name is now looked up without following a link; a place that is
  a link must lead to a directory, and every folder on the way to a place, as written and as
  resolved, must be shut to `cand`.
- **`task.toml` recounted how the floor was set**, and `/app/ATTRIBUTION.txt` recorded when the
  corpus sources were fetched and which byte ranges were read. Both now keep only what holds for
  the task as it ships: the scoring rule, and the sources, revisions, licences and the corpus
  archive's checksum.
- A batch's bound is now 645 s; ten batches and the staging fit in 6,829 s of the 7,200 s.
- Checks run: `checks/dry_run.py` 300 of 300 (new: real counters stopped at a scaled 2 s wall or
  by the watch, or ending just before it, read as stated with no unjudged outcome; a list showing
  no process while a child is left never ends a batch; the byte limit at 100 and 101 bytes with
  a file at an ordinary path, below 65 levels and behind a link; the machine's shortage with no
  leftover, a negligible one, leftovers that account for it and a shortage beyond them; a link
  left under a place's name and a place reached through a folder open to `cand`).
- Status: this version is on the platform; no model runs are planned on it for now. One model run
  on the sixteenth version stopped early when the agent's content filter halted it, and it
  delivered no counter. Its zero says nothing about the task's difficulty. Further runs wait for
  a decision on such stops. Nothing in the brief or the task was changed because of them.

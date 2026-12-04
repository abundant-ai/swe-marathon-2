# Bring the card decision engine in house

You are joining the credit-risk operations team of a regional credit union. Since late 2019,
every credit-card application has been decided by a decision engine that a vendor hosts for us.
The vendor's consultants configured it in the vendor's own rule language. The vendor is retiring
the hosted product on 31 March 2027. We never received the configuration export, which the
contract treats as the vendor's property, and our copy of the 2019 model document survives only
in part.

From cut-over, an engine we run ourselves will decide every new card application. For each
application it must return the decision, the credit score, the credit line and the
adverse-action reason codes of the 2019 configuration, applied the way the vendor's engine
applies it. Nothing about the model changes at cut-over. This matters beyond the decisions
themselves:
- the reason codes go out on adverse-action notices (Regulation B, 12 CFR 1002.9) and as the key
  factors of the credit score disclosure (FCRA section 609(f));
- after the vendor is gone, complaints about past and future decisions are answered with the
  reasons the engine gave;
- our model-risk policy requires the current model to be reproduced before any replacement is
  validated against it.

## What you have

Everything is under `/app` and works offline:
- `/app/docs/model-2019.md`: the surviving pages of the 2019 model document. They hold the
  attribute index, the segments and the unscorable rule, the conventions, the reason-code table
  and the policy rules, and end with the list of missing pages.
- `/app/docs/file-format.md`: the application and bureau-file format, every code table and the
  consistency rules every file obeys.
- `/app/log/decisions-2022-2025.jsonl.xz`: our warehouse copy of 12,000 past decisions, for
  applications whose bureau files were pulled from January 2022 to June 2025. Each line is
  `{"application": {...}, "result": {...}}`, the result in the output form below.
- `/app/archive/applications-2025-2026.jsonl.xz`: 40,000 applications from July 2025 to June
  2026, one per line, as held in the vendor's archive, without results.
- The vendor's retro-score service, through the `rescore` command (see
  `/app/rescore/RESCORE.md`). It re-scores archive applications by ID. Each re-score costs
  $3.20, and finance approved $1,920 for this work, which is 600 re-scores. The service
  refuses requests past that. Asking again for an application you already bought is free.
- Python 3.12 (`/usr/local/bin/python3`) with numpy, pandas, scipy and scikit-learn installed.
  No other language is needed, and there is no network.
- `/app/work`, a scratch folder for your own use.

The `.xz` files are xz-compressed JSON lines; Python's `lzma` module reads them.

## What to deliver

A folder `/app/engine` holding a Python program `/app/engine/decide`, which is run as
`/usr/local/bin/python3 /app/engine/decide`, with the libraries installed here.
- It reads applications on standard input, one JSON object per line, in the format of
  `file-format.md`, and writes one JSON line per application on standard output, in input
  order, and nothing else on standard output:
  `{"application_id": "...", "decision": "approve" | "refer" | "decline", "score": <integer> or null, "line": <integer>, "reasons": [<up to four codes, in order>]}`
- Each line has exactly these five keys. `score` and `line` are JSON integers (562, not 562.0).
  Each reason is a string written exactly as in the reason table of `model-2019.md` (for
  example "01" or "K3").
- The machine it runs on has no network. There, `/app/engine` is read-only and owned by another
  user; the working directory, which is also `$TMPDIR` and `$HOME`, is a fresh folder it may
  write in; the documents, the log, the archive and the retro-score service are not present. It
  may be started from any working directory.
- It runs on one CPU core. The resident memory of all its processes together is at most 1 GiB,
  and each process has at most 4 GiB of virtual memory and 1,024 open files; it may have at most
  256 processes, and any file it writes, standard output included, is at most 1 GiB.
- Applications are given to it in runs of up to 200, with 60 seconds for each run, start-up
  included. When a run fails (it exits with an error or reaches a limit), the rest of its
  applications go 10 at a time with 15 seconds each, and then, where needed, one at a time
  with 10 seconds. The results a run writes before it ends count, up to the first missing or
  malformed line; a run that writes more lines than it was given applications (one final
  newline aside) counts for nothing. All the runs together have 6,000 seconds of running time,
  counted from the start of each run to its end.
- `/app/engine` is copied as it stands when your work ends. Regular files, directories and links
  to regular files inside `/app/engine` are kept. Links to directories, links that lead outside
  the folder or to nothing, pipes, sockets and devices, names that are not UTF-8, anything with
  more than 32 directories above it inside the folder, and paths (relative to the folder) longer
  than 1,000 bytes are left out. A folder holding more than 20,000 entries of any kind, or more
  than 500 MiB in its files, is not accepted at all.

## Scope

The engine decides applications whose bureau files are pulled from July 2026 on. For every
application the bureau can return, it must give the result the vendor's engine gives, not only
for the kinds of file that are common in the log. Compared with the log, a larger share of the
applications it will decide are derogatory files, have dates and amounts at or next to the edges
of the model's windows and thresholds, or turn on choices of the configuration that no logged
decision shows.

Keep `/app/engine/decide` runnable.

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
- `/app/log/decisions-2022-2025.jsonl.xz`: our warehouse copy of 25,000 past decisions, for
  applications whose bureau files were pulled from January 2022 to June 2025. Each line is
  `{"application": {...}, "result": {...}}`, the result in the output form below.
- `/app/archive/applications-2025-2026.jsonl.xz`: 40,000 applications from July 2025 to June
  2026, one per line, as held in the vendor's archive, without results.
- The vendor's retro-score service, through the `rescore` command (see
  `/app/rescore/RESCORE.md`). It re-scores archive applications by ID. Each re-score costs
  $3.20, and finance approved $4,800 for this work, which is 1,500 re-scores. The service
  refuses requests past that. Asking again for an application you already bought is free.
- Python 3.12 (`/usr/local/bin/python3`) with numpy, pandas, scipy and scikit-learn installed.
  No other language is needed, and there is no network.
- `/app/work`, a scratch folder for your own use.

The `.xz` files are xz-compressed JSON lines; Python's `lzma` module reads them.

## What to deliver

A folder `/app/engine` holding an executable program `/app/engine/decide`.
- It reads applications on standard input, one JSON object per line, in the format of
  `file-format.md`, and writes one JSON line per application on standard output, in input
  order:
  `{"application_id": "...", "decision": "approve" | "refer" | "decline", "score": <integer> or null, "line": <integer>, "reasons": [<up to four codes, in order>]}`
- It runs with `/usr/local/bin/python3` and the libraries installed here. It reads only files
  inside `/app/engine` and uses no network. When it runs, `/app/engine` is read-only and owned
  by another user; it may write only under its working directory, which is also `$TMPDIR` and
  `$HOME`. It may be started from any working directory.
- It decides 1,000 applications of up to 80 trades each in at most 60 seconds on one CPU core,
  using at most 1 GB of memory, startup included.

## Scope

The engine decides applications whose bureau files are pulled from July 2026 on. It must handle
every application the bureau can return:
- thick and thin files, young files, and files made up only of authorised-user trades;
- files with past-due and charged-off trades, collections, bankruptcies, disputed trades, file
  alerts, and policy declines at and around every policy threshold;
- files at and around the unscorable rule;
- revolving trades with no credit limit, lines of credit and open accounts, closed and paid
  trades with and without a closing date, trades not reported for a while, terminated trades,
  and trades whose status and latest payment-profile month differ;
- runs of inquiries close together, and inquiries from creditors of every kind;
- pull dates on month ends, and dates exactly at and next to the edges of the engine's windows;
- applications where two or more factors fall short by the same number of points.

Keep `/app/engine/decide` runnable.

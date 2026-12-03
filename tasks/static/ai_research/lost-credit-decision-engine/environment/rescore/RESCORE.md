# The retro-score service

The wind-down agreement lets the credit union buy re-scores of applications in the vendor's
archive. The vendor re-runs its engine on the archived application and returns the decision,
score, line and reasons. The service answers only for application IDs in the vendor's archive,
which are the 40,000 applications of `/app/archive/applications-2025-2026.jsonl.xz`. It takes
an ID and nothing else: it cannot re-score an application the vendor does not hold, or a changed
copy of one.

Each re-score costs $3.20. Finance approved $4,800 for this work, which is 1,500 re-scores. The
service refuses any new ID once 1,500 have been bought. Asking again for an application already
bought is free and returns the same result. An ID that is not in the archive is refused and not
charged.

Usage:

    rescore <application-id>                     # one application
    rescore <application-id> <application-id>    # several
    rescore - < ids.txt                          # IDs from a file, one per line
    rescore --balance                            # budget, bought, remaining

Each result is one JSON line in the engine's output form:

    {"application_id": "<application-id>", "decision": "approve", "score": 801, "line": 9900, "reasons": ["31", "27"]}

(The values above only show the form.) Results bought are appended to
`/app/rescore/purchased.jsonl`. Each answer takes about a fifth of a second.

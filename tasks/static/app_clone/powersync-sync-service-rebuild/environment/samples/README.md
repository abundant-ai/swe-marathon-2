# Sample apps

Twelve of our apps, each with its `schema.sql` (and `rows.sql` where it has sample rows)
and its working `sync.yaml`; six of them also keep, in `drafts/`, an earlier version with a
mistake one of our developers made. `answers/` holds what PowerSync 1.29.1's validation
route answered for `sync.yaml` and for each draft (the `data` of the answer, without `ts`,
connection entry cut to `id`, `tag` and `tables`). Six apps also have a lab recording:
`session.json` is the timeline, `lab-session.json` the complete session file it was run
from (see `/app/docs/LAB.md`), and `recording.json` what the lab returned.

- `depot-parts`: Parts catalogue and per-depot stock for the depot laptops; reservations a technician made.
- `crew-board`: Each crew's job board, and the notes on a job the technician opens.
- `clinic-rounds`: Ward rounds: the patients of a clinician's wards first, their observations after.
- `school-planner`: Teachers' planner: their classes' assignments and the submissions handed in.
- `port-manifests`: Port crews see the manifests and containers of the vessels in their token.
- `field-inspections`: Building inspectors: a district's open inspections, with a summary of each checklist.
- `sales-pipeline`: Field sales: a rep's own deals and the accounts of the territories they cover.
- `team-chat`: Crew chat: the channels a person is in, with the newest messages of each.
- `warehouse-bins`: Bin counts kept in one table per year; the app shows the bins of the year asked for.
- `time-tracker`: Timesheets: a person's entries for the current fortnight and their projects.
- `tenant-assets`: One schema per council we maintain assets for; staff see their council's assets only.
- `sensor-readings`: Pump-station sensors: a technician's stations and their latest readings.

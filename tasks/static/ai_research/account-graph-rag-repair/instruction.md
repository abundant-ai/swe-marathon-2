# Make Vantrell's account graph trustworthy again

## Background

Vantrell Managed Services runs IT services for a few hundred business customers and keeps tens of
thousands of prospects in its CRM. Customer-success and escalation staff use the account graph
service, `acctgraph`, to answer questions from the staff console ("which contracts does this
customer hold on 3 March?", "who was on call for Managed Backup when that ticket came in?", "which
customers did this incident hit?") and to feed the graph explorer. Every night it takes in the
export of our CRM, contracts, org directory, on-call rota, memos, service catalogue, both
ticketing tools, incident post-mortems and the escalations chat, and the next night it takes in
that day's changes, including the CRM team's clean-up merges.

Nobody trusts it any more. The same customer shows up three times, a churned customer's deleted
contract still answers, edits never show up, building the index has slowed to several minutes
since the prospect lists were loaded, the nightly update runs longer than a full rebuild, answers never change
after an update, and it names a customer when nobody on file matches. The reports in
`/data/tickets` are only the symptoms people happened to notice.

Repair the service. Three documents in `/app/docs` are requirements, and where the current code
disagrees with them, the code is wrong:

- `RECORDS.md`, our record-keeping guide: what every record means and how records relate, which
  CRM records are one customer, what names a customer on a given day, how amendments, memos, the
  rota and codenames apply over time, and what each change in a feed does.
- `RULINGS.md`, the data team's past rulings on cases the guide leaves to them. New cases are
  decided the way those were.
- `REQUESTS.md`: every request kind, its answer and the evidence to cite, when to abstain, and the
  graph export.

The service will run on future exports and change feeds from the same systems, with customers,
names and changes it has never seen.

## Inputs

- `/app`: the service's source and its `acctgraph` command, which must stay runnable at all times.
- `/data/current/snapshot/`: last night's export.
- `/data/current/changes/`: tonight's change feed.
- `/data/current/requests-1.jsonl` with `answers-1.jsonl`: console requests on last night's
  records and the answers our analysts checked by hand; `requests-2.jsonl` with `answers-2.jsonl`:
  requests after tonight's changes, with their checked answers. Each checked answer cites one
  acceptable record per piece of evidence.
- `/data/tickets/`: the users' reports.

## Requirements

Keep these commands and formats:

    acctgraph ingest EXPORT_DIR --index INDEX
    acctgraph update CHANGES_DIR --index INDEX
    acctgraph ask --index INDEX --requests REQUESTS.jsonl --out ANSWERS.jsonl
    acctgraph export --index INDEX --out GRAPH_DIR

- `ingest` builds a new index from an export. `update` applies one night's `changes.jsonl` to an
  existing index; the export is not available to it, so whatever it needs must already be in the
  index. Nights are applied in order, any number of them, each with its own `update`.
- `ask` answers every request in the file, one line per request, as `REQUESTS.md` says. The
  answers must reflect every change applied so far. Requests can arrive in several files, one
  `ask` per file.
- `export` writes the graph files `REQUESTS.md` describes.
- A wrong answer costs us as much as a right one saves; an abstention costs nothing and saves
  nothing. Every answer must cite its evidence as `REQUESTS.md` says, and never a record that is no
  longer on file.

## Limits

The service runs as an ordinary user with no network, using only Python 3.12 and its standard
library. Everything it needs at run time must be in `/app`, which must stay under 1 GB and 20,000
files with no file over 256 MB. It writes only to the index directory, the output paths and
`/tmp`. Only the index directory persists from one command to the next: `/tmp` is emptied after
every command, `/app` is read-only while the service runs, and links and non-UTF-8 file names in
`/app` are not kept. Each command may use at most 512 processes and threads, 6 GB of address space
per process and 1 GB per file it writes.

Our exports hold about 45,000 CRM records and 12,000 other records, a night's feed about 3,500
changes of which up to 2,000 are CRM merges, and a request file about 200 requests. At that size
each command must finish within these limits: `ingest` 5 minutes, each `update` 2 minutes, each
`ask` 2 minutes and `export` 1 minute. A command still running at its limit, or stopped by one of
the other limits, is stopped; whatever it has not written by then is lost.

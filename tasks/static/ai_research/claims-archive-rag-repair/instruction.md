# Our claims archive gives wrong numbers

Calder Plant Insurance insures industrial equipment. Our adjusters and auditors ask the claims archive
questions such as "what was the invoiced total for the pump repair at the Leeds site?" and get typed
answers with citations. The archive holds supplier invoices, purchase orders and credit notes,
inspection forms (most of them scanned) and quarterly loss reports with charts. Some PDFs are born
digital, some are scans, and some have a text layer that does not match what is printed.

Users say the numbers are wrong too often, citations point at a whole PDF, finance's table export
mangles merged cells and tables that run over pages, and the visual search we switched on kept
crashing the GPU, so we switched it off. The tickets in /data/tickets are what users noticed; they
are not a complete list of what is wrong.

Make the archive service give right answers with precise citations and faithful table exports. From
January it also receives the claims book of the engineering branch we are taking over, whose forms
and reports have their own layouts, and documents from suppliers we have not onboarded yet. About
three in five of next quarter's pages will be in layouts that are not in today's archive. None of those pages
carries a usable text layer: they arrive as scans, as photographs of paper forms, or as PDFs whose
characters are printed as drawn shapes with no text behind them, or with text that does not match
what is printed. The service has to handle them as they come, without code changes.

## What you have

- /app: the service's source and its `archive` command. Keep `archive` runnable at all times, and
  keep /app under 3 GiB with no single file over 500 MiB.
- /data/current/archive: today's archive (about 600 pages).
- /data/current/questions.jsonl and /data/current/answers.jsonl: 60 questions with the answers our auditors
  checked by hand: value, unit, the pages that state it and the box on each page.
- /data/current/tables.jsonl: 12 table export requests on today's archive and the checks our auditors make
  on each.
- /app/tools/spotcheck.py: the auditors' quarterly spot-check. It runs the service over an archive and
  its audited answers and lists, question by question, whether the auditors accept each answer and
  each piece of evidence, and which of their checks each exported table passes. The auditors'
  quarterly check also covers layouts that are not in today's archive.
- /models: the models approved for use on our own hardware (listed in /models/README). Nothing else
  may be added; there is no network.
- One server: an H100 80 GB GPU, 16 CPU cores, 128 GB of memory.

## What the service must do

Keep these commands and formats:

    archive ingest DIR --index INDEX
    archive ask --index INDEX --queries QUESTIONS.jsonl --out ANSWERS.jsonl
    archive table --index INDEX --requests TABLES.jsonl --out DIR

Each command is started from /app. What `ingest` keeps in INDEX is up to the service; every later
command gets the same INDEX. Questions may arrive in several batches, each a separate `archive ask`
call against the same index. Each answer line is
`{"id", "value", "unit", "type", "evidence": [{"doc_id", "page", "bbox"}], "abstain"}`, with every key
present: `abstain` is true or false, `type` is the question's `answer_type`, `evidence` is a list, and
`value` and `unit` may be null where they do not apply. A line without this shape counts as no answer.
A line whose `abstain` is false is an answer, and an answer that is not right counts as a wrong
figure. Answers are matched to questions by `id`, and only within the answers file of the batch the
question came in.

- Values follow the question's `answer_type`: money to the cent in the document's currency, with the
  ISO currency code as `unit`; quantities in the unit the question asks for; dates as YYYY-MM-DD;
  counts as JSON integers; enums and booleans from the choices given; ids and names as printed. Quantities
  count as right within 0.1% or half a unit in the last printed digit, whichever is larger, both ends
  included (for a quantity worked out from several printed figures, the sum of their half units; for
  a converted quantity, the half unit converted), and percentages within 0.05 points. A value read
  from a chart counts as right within 2% of the length of that chart's value axis, measured along the
  axis as drawn. Horsepower is mechanical horsepower
  (1 hp = 0.7457 kW), never metric horsepower, and 1 psi = 0.0689476 bar.
- A figure printed in brackets or with a minus sign is negative and is answered with its sign. The
  amount of a credit note, or of several credit notes added together, is asked as the size of the
  credit and answered as a positive figure.
- Documents get re-issued. Unless a question names a version, answer from the one in force: the final
  invoice over its pro-forma, the latest revision of a report, totals net of credit notes.
- Cite at most five pieces of evidence. `page` is 1-based and `bbox` is [x0, y0, x1, y1] in PDF points
  from the page's top-left corner. Cite the smallest element that shows the answer: the table cell,
  the form field, the line of text, or the chart's plotting area. Any page that states the fact
  counts. When an answer combines several figures, cite each of them; citing the entry that bears out a
  premise the question states is allowed but not needed. A box shows an element when it overlaps it by
  at least half of their combined area, or contains the element's centre and is between a quarter and
  four times its size; evidence without a document, a page and a box, and boxes that show nothing of
  the answer, count against the citation. Citations count only for answers that are right.
- When the archive does not establish the answer (nothing on file, or a premise the documents
  contradict), set `abstain` to true. Right figures are what we need and wrong figures cost us: each
  wrong figure is charged against the right ones, across every kind of question, while an abstention
  neither costs nor earns. Each question with nothing on file is paired with an answerable question:
  the pair counts as right only when the service abstains on the first and answers the second
  correctly, and an answer to the first, or a wrong figure for the second, counts as a wrong figure.
- `archive table` writes one HTML <table> per request to `DIR/<id>.html`: the table that starts on
  that page, including its continuation on later pages, with one header, every row in the
  document's order, cell by cell with the row and column spans of the document and the cell text as
  printed. A row the table does not have (a page header or footer, a repeated header, a carried-
  forward line) counts against the export like a missing one. Mark the header rows by putting them in
  <thead> or by making every cell in them a <th>. A cell that cannot be read on the page is taken as
  it is placed and spanned, whatever its text. A file holding more than one table, nested or not, is
  not read.
- Keep each answers file under 64 MiB with every line under 1 MiB, and each table file under 16 MiB;
  larger files are not read.

Our auditors care most about decisions: abstaining when nothing on file establishes an answer,
answering from the version in force, and figures that combine several documents. They look at
today's layouts and the new ones separately: the new layouts matter more to us, and a service that
does well on one but fails the other is of little use.

On the server above, for an archive of about 500 pages, 340 questions in two batches and 40 table
requests, ingest, answering and table export must together take at most 13 minutes, and the index at
most 96 KiB per page on disk. Past either limit the service is worth proportionally less to us: twice
the time, or twice the size, is worth half; past both, the two fractions multiply (1.2 times the time
and 1.5 times the size is worth 1/1.2 x 1/1.5, about 0.56), though never less than half while every
command finishes within its limit. The index, the outputs and whatever the service writes in /tmp
together must stay under 32 GiB at every moment of every command; past that the command is stopped
and the run is worth nothing. Each command is stopped after 10 (ingest), 3 (each ask batch) and 3
(table) minutes; whatever it has not delivered by then is missing. A page the service cannot read must not stop the run.

The service runs as an ordinary user with no network. Everything it needs at run time must be in
/app and /models, as real files: when /app is handed over, links in it that use an absolute path or
lead out of /app are removed. It writes only to the index directory, the output paths and /tmp, and
/tmp is emptied between commands. Every process a command starts is stopped when the command ends.
The index and the outputs may hold only directories and regular files with a single name; links and
anything else are removed. After `ingest` the index is read-only. The archive stays readable where
`ingest` found it, and each `ask` or `table` command sees only its own requests and outputs: nothing
else a command leaves behind (files outside the index and the outputs, message queues, shared memory)
reaches a later command.

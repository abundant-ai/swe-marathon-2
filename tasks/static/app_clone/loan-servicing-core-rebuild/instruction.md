# Replace our lending core

Larkspur Microfinance lends to small businesses from forty branches. Our loans are serviced by a vendor's lending
core whose licence ends this quarter, and the vendor will not run it for us any longer. Four systems call that core
and none of them can change this year: the field-collections app, the payment-gateway callback, the credit-bureau
extract and the data-warehouse loader. We need our own core that answers them exactly as the old one does.

## What you have

- `/app/docs/api-reference.md`: every route our systems call, the checks made on each request with their error
  codes and order, and the shape of every answer.
- `/app/docs/servicing-manual.md`: how the core computes schedules, interest, fees and penalties, how it splits
  payments, ages arrears, handles backdated postings, reversals, reschedules, charge-offs and write-offs.
- `/app/examples/`: six recorded histories, each request with the old core's answer.

No copy of the old core is available to run. The machine is offline; it has Python 3.12 with its standard library
(SQLite included) and nothing else to build on.

## What the new core must do

Implement every route of the API reference with the behaviour the two documents describe. Our systems depend on
every detail of the answers: status codes, error codes, their fields and their order, every amount to the last
digit, dates, statuses and list order. Keys within a JSON object may come in any order.

The core runs many tenants side by side. A busy tenant holds up to two dozen loans on two or three products and goes through
a year or two of business dates. Its loans see everything the documents allow: on-time, early, late, partial and
backdated repayments, reversals, interest waivers, fees, overdue penalties, holidays added along the way, reschedules,
charge-offs, recoveries and write-offs, on products using any of the settings the API accepts. Our systems also send
requests the core must refuse, and they rely on the refusal they get.

Answer each request within a few seconds, including reads of a loan with years of history, and serve up to eight
requests at a time. Every accepted change must survive a restart of the service, including a kill without warning.

## What to deliver

Put the service in `/app/server`, with an executable `/app/server/run` that takes no arguments. It must listen on
`127.0.0.1` at the port given in the `PORT` environment variable, answer `GET /api/health` within 60 seconds of
each start, and keep running until stopped. It should exit promptly on SIGTERM. Keep all of its data in the
directory named by `DATA_DIR`, and nowhere else.

The deployment machine has 4 cores and 8 GB of memory and the same Python 3.12 with its standard library. Everything
else the service needs must be inside `/app/server`. Links pointing outside that directory are replaced by copies of
their targets. Including those copies, `/app/server` may contain at most 100,000 files and directories and use at
most 1 GB, its paths may be at most 1,000 bytes long, and a file may have at most 1,000 hard links. Leave enough free
disk space for another copy of the directory; a directory over these limits, or without room for its copy, cannot be
deployed.

The service runs as an unprivileged user. It can read `/app/server` and write only to `DATA_DIR`. It may use at most
4,096 threads, each file it writes may be at most 4 GB, each process has at most 6 GB of address space, and all its
processes together may use at most 6 GB of memory.

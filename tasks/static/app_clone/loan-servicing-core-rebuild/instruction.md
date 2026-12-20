# Replace our lending core

Larkspur Microfinance lends to small businesses from forty branches. Our loans are serviced by a vendor's lending
core whose licence ends this quarter, and the vendor will not run it for us any longer. Four systems call that core
and none of them can change this year: the field-collections app, the payment-gateway callback, the credit-bureau
extract and the data-warehouse loader. We need our own core that answers them exactly as the old one does.

## What you have

- `/app/docs/api-reference.md`: every route our systems call, the checks made on each request with their error
  codes and order, and the shape of every answer.
- `/app/docs/servicing-manual.md`: how the core computes schedules, interest, fees and penalties, how it splits
  payments, ages arrears, handles tranches, backdated postings, reversals, reschedules, charge-offs and write-offs.
- `/app/examples/`: six recorded histories, each request with the old core's answer.

No copy of the old core is available to run. The machine is offline; it has Python 3.12 with its standard library
(SQLite included) and nothing else to build on.

## What the new core must do

Implement every route of the API reference with the behaviour the two documents describe. Our systems depend on
every detail of the answers: status codes, error codes, their fields and their order, every amount to the last
digit, dates, statuses and list order. Keys within a JSON object may come in any order.

The core runs many tenants side by side. A busy tenant holds up to two dozen loans on two or three products and goes
through a year or two of business dates. Its loans see everything the documents allow: loans of up to 120
installments, rate steps, disbursements in several tranches, interest recalculated at the start of each period or on
the daily balance, on-time, early, late, partial and backdated repayments, reversals of any transaction, interest
waivers, fees, overdue penalties, holidays added along the way, reschedules, charge-offs, recoveries and write-offs,
on products using any of the settings the API accepts. Our systems also send requests the core must refuse, and they
rely on the refusal they get.

Our busiest stretch is about 27,500 requests from two dozen tenants. Most tenants' traffic comes in alongside other
tenants', up to eight requests at a time; about 14,000 requests come from tenants whose traffic arrives with nothing
else running, one request after another, around restarts of the core. All of it has to be answered within 90
minutes, so keep the average answer well under a quarter of a second, and never let one take more than a few
seconds, including reads of a loan with years of history.

Every accepted change must survive a restart of the service. Our operators stop the core with SIGTERM and kill it if
it is still running 30 seconds later, and sometimes it is killed without warning, straight after it has answered.

## What to deliver

Put the service in `/app/server`, with an executable `/app/server/run` that takes no arguments. It must listen on
`127.0.0.1` at the port given in the `PORT` environment variable, answer `GET /api/health` within 60 seconds of each
start and within 30 seconds at any later time, and keep running until stopped. Keep all of its data in the directory
named by `DATA_DIR`: whatever it writes anywhere else may be gone when it is restarted.

The deployment machine has 4 cores and 8 GB of memory and the same Python 3.12 with its standard library. Everything
else the service needs must be inside `/app/server`. Links pointing outside that directory are replaced by copies of
their targets. Including those copies, `/app/server` may contain at most 100,000 files and directories and use at
most 1 GB, its paths may be at most 1,000 bytes long, and a file may have at most 1,000 hard links. Leave enough free
disk space for another copy of the directory; a directory over these limits, or without room for its copy, cannot be
deployed. The name `/app/server/.fsmaint-manifest` is reserved: the deployment writes its own file there, and
anything you leave under that name is replaced.

The service runs as an unprivileged user. It can read `/app/server`, and the only place it keeps anything across
restarts is `DATA_DIR`. It may use at most 4,096 threads, each file it writes may be at most 4 GB, each process has at
most 6 GB of address space, and all its processes together may use at most 6 GB of memory.

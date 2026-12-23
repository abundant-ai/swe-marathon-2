# Examples

Two warehouses our analysts work in, each with its catalog file and the scripts and notebook sessions they wrote
against it. Next to every `NAME.sql` is `NAME.out.jsonl`: the result the analyzer gives for each statement of that
file, in the format of `/app/INTERFACE.md`, when it is run as

    gsqla --catalog catalog.sql scripts/NAME.sql

from the warehouse's folder. Some statements are wrong, as written; their results are the errors the analyzer reports.

- `lending/`: a public library's members, books, loans, holds and fines.
- `clinic/`: an outpatient clinic's patients, clinicians, visits, invoices and lab results.

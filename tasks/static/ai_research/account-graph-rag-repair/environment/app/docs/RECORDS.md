# The nightly export and the change feed: what each record means

This is the customer-success team's record-keeping guide. It says what our source systems export,
how the records relate, and which facts the account graph must take from them. Where this guide
and the records seem to disagree, the guide is right about what the records mean.

The data team has ruled on the cases where records can be read more than one way. Their past
rulings are in `RULINGS.md`; new cases are decided the way those were. Where this guide says a
question is settled by the rulings, the rulings are the requirement.

Dates are `YYYY-MM-DD` and times UTC unless a source says otherwise. "On a day" means at any time
of that day; a period from one day to another includes both days.

Everything is decided on the records on file when the question is asked. A day in a question
only picks which dated facts apply (amendments, memos, rota rows, trading names, codenames); it
never brings back a record that has since been changed or deleted.

## 1. Layout of an export

```
crm/accounts.csv          crm_id,name,reg_no,website,postcode,created,manager
crm/name_history.csv      record_id,crm_id,former_name,changed_on
crm/trading_names.csv     record_id,crm_id,trading_name,since
crm/contacts.csv          contact_id,crm_id,name,email
contracts/contracts.csv   contract_no,crm_id,start,end,sla_tier,monthly_fee,services
contracts/amendments.csv  amendment_no,contract_no,effective,change,value
contracts/summaries/<contract_no>.txt
org/teams.csv             team_id,name
org/people.csv            employee_id,name,email,team_id
org/rota.csv              rota_id,team_id,employee_id,start,end
org/memos/<memo_id>.md
services/catalog.json
tickets/deskline.jsonl
tickets/tracewell.jsonl
incidents/<incident_id>.md
chat/<thread_id>.txt
```

Every record has an id (the first column, the file name without its extension, or the ticket id).
Ids are never reused for a different record.

Most CRM records are prospects: companies sales has been in touch with that hold no contract yet.
They are customers like any other as far as these records are concerned, and the CRM team's
nightly clean-up merges thousands of their duplicate records.

## 2. Customers

### 2.1 CRM records

Sales staff create CRM records by hand, so one company often has several: typed again by another
office, created for a trading name, or never cleaned up after a rename. A record carries:

- `name`: as typed. Case, punctuation, `&` versus `and`, and a legal form at the end (`Ltd`,
  `Limited`, `plc`, `LLP`, `Inc`, `LLC`, `GmbH`) vary between records of the same company. Two
  names are the same name when they are equal after case-folding, writing `&` as `and`, turning
  every run of characters that are not letters or digits into one space, and dropping one legal
  form from the end; a name that is only a legal form keeps it.
- `reg_no`: the company registration number, when the clerk had it. It is written in several ways:
  with spaces, hyphens or full stops, in lower case, or, for all-digit numbers, with leading zeros
  lost (a spreadsheet ate them; registration numbers that are all digits have eight). `08 412 337`,
  `8412337` and `0841-2337` are one number; so are `sc 104552` and `SC104552`.
- `website`: typed any way a browser accepts: with or without a scheme, `www.`, a port, a path, a
  query, a `#` fragment, a trailing dot or a slash, in any case. The company's web site is the host
  name that is left: `HTTP://WWW.Haldenfreight.co.uk:8080/contact#map` and `haldenfreight.co.uk.`
  are both `haldenfreight.co.uk`.
- `postcode`: with or without the space, in any case.
- `created`: the day the record was created.

### 2.2 Which records are one customer

What the records tell us about who is who:

- A registration number belongs to one company. Records carrying the same number are one
  customer. Records carrying different numbers are different customers however alike they look,
  unless the CRM team has merged them (2.4). A customer with a record that carries a number is a
  *numbered* customer.
- A web site belongs to the company whose numbered records use it, except that companies of one
  group sometimes share a site: a site that two or more numbered customers use places nobody, and
  a customer whose sites point at two or more numbered customers joins none of them. Records
  without a number that share a site no numbered customer uses are one customer.
- A name together with a postcode places a record without a number with the customer of another
  record that has the same name at the same postcode. A postcode alone, or a name alone, never
  makes two records one customer: business parks hold many companies, and unrelated companies
  share names. When what links customers by name and postcode reaches two or more numbered
  customers, it joins nothing.
- Contacts, contracts, tickets and the rest never decide who is the same customer; they only point
  at CRM records.

How these facts combine is settled by the rulings: which of them counts before which, what a merge
holds together, and what happens when a record reaches a customer only through other records.

### 2.3 The customer's key

A customer is reported by its key: the `crm_id` of its oldest record still on file (by `created`;
the rulings settle ties). Keys change when records are merged away, deleted, added or restored; the
key is always the one in force when the question is asked.

### 2.4 Merges, unmerges and deletions in the CRM

The change feed (section 8) can merge one CRM record (the merged-away record) into another. A merge
holds until the CRM team undoes it: the two customers the records belonged to at that moment, with
every change before it in the feed applied, are one customer from then on, whatever later changes do
to their fields or to other records. The rulings show what that means when records of a merge are
later deleted or put back.

The merged-away record is gone, but its id still stands for the record it was merged into (and,
if that record is merged in turn, for the one it went into) wherever it appears: in requests, and
in contacts, contracts and other records that point at it. Its name likewise keeps naming the
customer of the record it was merged into. Once that record is deleted, the merged-away id and
name name nothing.

The CRM team can undo a merge (`unmerge`): the merged-away record is back on file with the fields
it had when it was merged, its id names it again, and that merge no longer holds anything
together. Everything else that happened since stands.

A deleted CRM record is simply gone: its id names nothing, its name no longer names anyone, and
records that point at it (contacts, contracts, name history, trading names) belong to no customer
until a later change points them elsewhere.

Billing and the privacy desk address a customer by its key, as the key stood when they sent the
change: a change addressed to a key acts on the customer whose key that id is at that point of the
feed, and does nothing when that id is not then any customer's key.

### 2.5 Names that name a customer

People refer to customers by name in tickets, incidents and requests. On a given day, these name
a customer:

- the name of any of its CRM records on file;
- the name a merged-away record had when it was merged (2.4);
- a former name in `crm/name_history.csv` (people keep using old names after a rename);
- a trading name in `crm/trading_names.csv`, from its `since` day;
- a codename in force that day (section 7).

Names are compared as in 2.1. A name that names two or more customers on a day names none of them
that day, and neither does a name that names no customer.

## 3. Contracts

`contracts/contracts.csv` holds each contract's original terms: `start` and `end` (inclusive),
`sla_tier` (`Gold`, `Silver` or `Bronze`), `monthly_fee` in pounds (thousands may be separated by
commas) and `services`, the service ids it covers, separated by spaces. The contract belongs to
the customer of its `crm_id`.

`contracts/amendments.csv` changes terms from an `effective` day. `change` is one of `tier`,
`end`, `fee` (the new value), `add_service` or `remove_service` (a service id). The terms in force
on a day are the original terms changed by every amendment effective on or before that day (the
rulings settle amendments that take effect together). A contract is active on a day when that day
falls between its `start` and the `end` in force on that day.

`contracts/summaries/` holds the prose summary sent to the customer when the contract was signed.
It describes the original terms only.

## 4. Teams, services and ownership

`org/teams.csv` gives each team's current name. `services/catalog.json` lists each service with
the team that owned it from the catalogue's `since` day; before that day nobody owned it.
Ownership has moved since: each memo in `org/memos/` either moves one service to another team or
renames a team. A memo's `Effective:` line says from which day it applies; its `Date:` line says
when it was written, and it names teams as they were called on that date. A service's owner on a
day is set by the latest memo in effect by then, or the catalogue before any (the rulings settle
memos that take effect together). Renames change only a team's name, never its id.

A memo's body says what it does in one of these wordings (`<team>` is a team's name as it was on
the memo's `Date:`, `<new name>` the name a renamed team takes, dates written as `3 March 2025`):

| Memo | Wording |
| --- | --- |
| move | `From <date> the <team> team owns <service name> (<service id>), taking it over from the <team> team.` |
| move | `<service name> (<service id>) moves from the <team> team to the <team> team on <date>.` |
| move | `Ownership of <service name> (<service id>) passes to the <team> team with effect from <date>; the <team> team hands it over.` |
| rename | `From <date> the <team> team is called <new name>.` |
| rename | `The <team> team becomes <new name> on <date>.` |

A move's previous team is written `previous` when the service had no owner before.

## 5. The on-call rota

`org/rota.csv` assigns an engineer to each team for a period from `start` (included) to `end`
(excluded). Weekly rows run Monday 09:00 to Monday 09:00; shorter rows inside a week are swaps,
and a swap overrides the week it falls in (the rulings settle rows that overlap otherwise). The
engineer on call for a service at a time is the one the rota assigns, at that time, to the team
that owns the service on that day.

## 6. Tickets

Two tools. Deskline (older):

```
{"ticketId", "opened": "DD/MM/YYYY HH:MM" (UTC), "priority": "P1".."P4", "customer": typed name,
 "requester": email, "service": service id, "status"}
```

Tracewell (newer):

```
{"id", "created_at": ISO time, "severity": "sev1".."sev4" (sev1 is P1), "org": typed name,
 "reporter": {"email"}, "component": the service's catalogue name, "state"}
```

A ticket belongs to the customer of the contact who raised it (the contact whose `email` is the
requester's, ignoring case, when that contact belongs to a customer; the rulings settle an address
that several contacts share). Failing that, it belongs to the customer whose web site is the
requester's e-mail domain, when exactly one customer uses that site; failing that, to the customer
its typed name names on the day it was opened (2.5); failing that, to nobody.

## 7. Incidents and the escalations chat

An incident post-mortem starts with header lines: `Incident:`, `Title:`, `Started:` and
`Resolved:` (`YYYY-MM-DD HH:MM UTC`), `Severity:` (`P1`..`P3`), `Services:` (ids, comma
separated) and `Customers affected:` (names, separated by `;`, as the incident manager typed them,
or `none known`). The incident affected each customer that one of those names names on the day it
started (2.5).

Codenames come from the chat bot. In `chat/`, each line is `[YYYY-MM-DD HH:MM] user: text`. When
someone assigns a codename, `codebot` posts `<Codename> now refers to <name>`; the bot posts
`<Codename> is retired` when it is retired. A codename is given to a customer, not to a name: it
belongs to the customer that `<name>` named on the day of that line (2.5, without counting
codenames) among the records on file when the line reached us (in the export, or at its place in
a change feed), and it stays with that customer, the one holding the record that was that
customer's key then, from that line on until the bot retires it or assigns it again, whatever later
happens to the name. If `<name>` named no single customer then, the codename names nobody until it
is assigned again; if the record it stays with is merged away, it stays with the record that one
went into (2.4), and if it is deleted, the codename names nobody. A codename's state on a
day is its state at the end of that day, taking the bot's lines from every thread in time order
(lines with the same time in order of thread id, then of their place in the thread).

## 8. The change feed

Each night's changes arrive as `changes.jsonl` in a directory of their own, one change per line
in the order they happened (`seq`):

- `{"op": "put", "source": "<csv file or ticket file>", "record": {...}}` adds a record or replaces
  the record with the same id, with every field given.
- `{"op": "put", "source": "<directory>", "id": ..., "text": ...}` does the same for a text record
  (`org/memos`, `incidents`, `chat`, `contracts/summaries`). A chat thread that is put reaches us
  then, with all its lines.
- `{"op": "delete", "source": ..., "id": ...}` removes a record. Nothing else is removed with it:
  when a contract goes, its amendments and summary are deleted by their own lines.
- `{"op": "merge", "source": "crm/accounts.csv", "winner": crm_id, "loser": crm_id}` merges the
  loser into the winner (2.4).
- `{"op": "unmerge", "source": "crm/accounts.csv", "loser": crm_id}` undoes the merge that took
  that record away (2.4).
- `{"op": "move_contracts", "source": "contracts/contracts.csv", "customer": key, "to": crm_id}`:
  billing moves every contract that then belongs to the customer with that key onto the CRM record
  `to` (each such contract's `crm_id` becomes `to`; 2.4 says which customer a key names).
- `{"op": "erase", "source": "crm/accounts.csv", "customer": key}`: the privacy desk erases the
  customer with that key: every CRM record of that customer at that point is deleted. Nothing else
  is removed with them.

A record deleted one night can be put back on a later night; it is then on file again from that
night. The export itself is not available when a change feed is applied.

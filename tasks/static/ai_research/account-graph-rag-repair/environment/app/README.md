# acctgraph

The account graph service behind the staff console and the graph explorer.

    acctgraph ingest EXPORT_DIR --index INDEX
    acctgraph update CHANGES_DIR --index INDEX
    acctgraph ask --index INDEX --requests REQUESTS.jsonl --out ANSWERS.jsonl
    acctgraph export --index INDEX --out GRAPH_DIR

`bin/acctgraph` runs the `acctgraph` package with the system Python (3.12, standard library only).

| Module | What it does |
| --- | --- |
| `sources.py` | reads a nightly export into tables |
| `index.py` | the index directory: tables, the alias list, customer keys and the graph file |
| `graph.py` | builds the graph from the tables: customers, names, contracts, ownership, rota, tickets, incidents |
| `matching.py` | matches typed names against known aliases |
| `update.py` | applies a night's change feed |
| `ask.py` | answers console requests |
| `export.py` | writes the graph explorer's files |

`docs/RECORDS.md` describes the export and the change feed, `docs/RULINGS.md` holds the data team's
past rulings on cases the guide leaves to them, and `docs/REQUESTS.md` describes the requests, their
answers and the graph export.

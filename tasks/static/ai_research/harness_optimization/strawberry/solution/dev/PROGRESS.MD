# Progress

This is the reference memory store for the strawberry task, written by the task author. It is a simple baseline, not a tuned system.

## Version 1

- `observe` stores every message of a finished visit in SQLite with its date, and indexes the text for full-text search. A batch that was already saved is skipped.
- `recall` searches that index with the words of the current request, ranks the matches by BM25, and adds recent lines that read like a decision or a changed preference.
- The returned text is cut to the requested token allowance.
- It makes no model requests.

## Status

- No visits or requests were generated to test or tune this store. `v1/design.md` describes the design and what it does not do.

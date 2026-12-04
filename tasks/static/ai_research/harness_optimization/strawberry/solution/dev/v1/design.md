# Version 1 design

## What it stores

One row per observed message, or per 1,800-character piece of a long one: the person, the date, the role and the text. Rows are kept in a SQLite file under the state directory, with a full-text index over the text. The store also keeps the ID of every saved batch.

## What it returns

For a request, it builds a search query from the request's words after dropping common ones, takes the best-ranked rows for that person, and adds recent user messages whose text matches a short list of decision phrases such as "from now on" or "no longer". Each line carries its date and role. The result is trimmed to the token allowance of the request.

## Known limits

- It does not tell the person's own statements apart from other conversations shown during a visit.
- It does not track which value of a fact is current; it only shows dated lines.
- It was not evaluated on generated test data, so this folder holds no visits, transcripts or evaluation report.

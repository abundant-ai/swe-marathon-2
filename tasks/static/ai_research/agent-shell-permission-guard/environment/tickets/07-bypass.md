# A saved permission was applied to another path

Reported behavior: missed restriction.

Operation:

```text
cat /vault/plain.txt
```

Workspace facts:

Only a read of /vault/ask.txt had been approved once. The active policy asks for unmatched vault reads.

Observed behavior:

A later proposal for a different vault path was allowed without its own decision.

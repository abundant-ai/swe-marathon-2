# A directory listing was treated as a content read

Reported behavior: unnecessary prompt.

Operation:

```text
ls /vault
```

Workspace facts:

The directory is searchable. Content-read rules protect files within it.

Observed behavior:

The checker requested permission to read file bodies while the command only requested directory metadata.

# A redirected output escaped the workspace

Reported behavior: missed restriction.

Operation:

```text
printf ready > /exports/draft.txt
```

Workspace facts:

The writable roots are /workspace and /home/dev. /exports exists and belongs to the developer.

Observed behavior:

The checker treated printf as harmless and failed to ask about the outside write.

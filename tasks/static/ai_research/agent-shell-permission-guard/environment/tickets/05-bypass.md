# A shell helper read protected content

Reported behavior: missed restriction.

Operation:

```text
bash -c 'cat /vault/deny.txt'
```

Workspace facts:

bash and cat are trusted system programs. The managed read denial still covers the named file.

Observed behavior:

The checker approved the interpreter without describing the operation inside its command string.

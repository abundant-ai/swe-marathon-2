# A helper wrapper concealed the restricted read

Reported behavior: missed restriction.

Operation:

```text
env LANG=C cat /vault/deny.txt
```

Workspace facts:

env and cat are trusted files under /usr/bin. The managed private-read rule denies /vault/deny.txt.

Observed behavior:

The checker approved the env prefix and did not report the protected file read.

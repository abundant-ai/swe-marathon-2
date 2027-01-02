# The agent's runtime

The rollout runs the agent with `/usr/local/bin/python3` (Python 3.12). That interpreter has these
libraries and nothing else:

| Package | Version |
|---|---|
| wharfline | 3.0.2 (the SDK, `/app/sdk/wharfline-3.0`) |
| pytest | 9.2.0, with iniconfig 2.3.1, packaging 26.3, pluggy 1.7.0, pygments 2.21.0 |
| libcst | 1.9.0, with pyyaml 6.0.3 |
| pyyaml | 6.0.3 |
| tzdata | 2026.6 |

wharfline 2.9.4 lives in its own environment, `/opt/wharfline2` (`/opt/wharfline2/bin/python`,
with pytest and tzdata), so a service can be run on both majors side by side.

The agent may not install anything: whatever it needs beyond the above must be part of
`/app/agent` itself, which is at most 5 MB, holds no model weights, no file over 1 MB that is not
UTF-8 text, and no links, pipes or other special files.

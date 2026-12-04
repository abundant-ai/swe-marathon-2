# Latency and resources

Our serving hosts give the engine one core. Every time limit below is for one core of our reference
machine and is multiplied by that machine's speed factor `c`: `/app/bin/calibrate` prints `c` for the
machine it runs on (1.0 on the reference machine; a slower machine gets a larger factor, between 1 and 5).
The limits are serving requirements for every vocabulary we serve, of up to 262,144 tokens.

| What | Limit |
| --- | --- |
| `compile`: the time from sending the request to reading the answer | 2,000 ms x c |
| `mask`: the median, over one response, of the time from sending the request to reading the whole answer | 600 ms x c |
| Start and `vocab`: from starting the process to reading the `vocab` answer | 5 s x c |
| A whole session in a fresh process: start, `vocab`, `compile`, and every request of its response | (8 s + 660 ms for every `mask` request of the response) x c |
| A session in a fresh process with no response: start, `vocab`, its compiles and its other requests | (8 s + 2 s for every `compile` after the first) x c |
| The checks between a session's first `compile` and its response (`free`, or a `compile` of another schema and one of the same schema in another whitespace mode, each with its first `mask` and `accepting`, then `free`; then `compile` again and `reset`), on a clock of their own | 10 s x c |
| `quit`: exiting after the request | 2 s x c |
| Address space of the engine process | 3 GB |
| Processes (threads included) of the engine, and the size of any file it writes | 256; 256 MiB |

The session limit is the sum of the others: 5 s to start, 2 s to compile, 600 ms for each mask, with room
for the other requests (a response of 100 tokens has about 74 s). The times are what our scheduler sees,
measured from its side of the pipes, with other engines serving on the machine's other cores. A session
that passes its limit or uses more memory is ended, and whatever it had not answered by then counts as not
answered.

Our build machine serves the sessions of a delivery several at once, one per core, in rounds: a round lasts
as long as its slowest session. Every session of a delivery is served; a delivery is never judged on part
of its sessions.

How the limits are used: a session is replayed from the empty response, request by request, and the first
wrong answer ends it; everything after it counts as not answered. Every part of the engine is put into
service as soon as it is exact: credit is for the exact part of a response before its first wrong answer,
and more for a response answered exactly to the end, so an engine that is exact on part of the dialect is
worth delivering. A step at which the response is already a complete document (the eos token allowed,
`accepting` answered `yes`) counts for more than the steps that lead to it: a response that cannot end is
not worth much. Speed counts only for responses answered exactly to the end: each one's compile time
and median mask time are held against the first two limits, and an exact engine that is slower than them
is still used, with less traffic. Exactness comes first.

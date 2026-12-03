# Latency and resources

Our serving hosts give the engine one core. Every limit below is for one core of our reference machine and
is multiplied by that machine's speed factor `c`: `/app/bin/calibrate` prints `c` for the machine it runs
on (1.0 on the reference machine; a slower machine gets a larger factor, between 1 and 5).

| What | Limit |
| --- | --- |
| `compile`, the median over fresh processes of the time from sending the request to reading the answer | 2,000 ms x c |
| `mask`, the median over a response of the time from sending the request to reading the whole answer, on a vocabulary of 160,000 tokens | 600 ms x c |
| A whole session in a fresh process: start, `vocab`, `compile`, and every request of a response of up to 100 tokens | 40 s x c |
| Address space of the engine process | 3 GB |

The times are what our scheduler sees, measured from its side of the pipes, with other engines serving on
the machine's other cores. A session that passes its 40 s or uses more memory is ended, and whatever it had
not answered by then counts as not answered. The first two limits are generous on purpose: they are there
to keep an engine usable, not to rank fast engines.

How the limits are used: every part of the engine is put into service as soon as it is exact, so an engine
that is exact on part of the dialect is worth delivering, and an exact engine that is slower than the first
two limits is still used, with less traffic. Exactness comes first; speed counts only where the masks are
exact, and is weighed on our in-house vocabularies.

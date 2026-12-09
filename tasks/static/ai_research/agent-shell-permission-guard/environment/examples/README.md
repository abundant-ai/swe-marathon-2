# Example conversations

Each file under `sessions/` contains two arrays, `requests` and `responses`.
Corresponding array elements form one request and its expected response. Use
one guard process for the complete file, including any close followed by open.
Use a fresh process for the next file.

A request object is serialized as one UTF-8 JSON line. A request string is a
literal UTF-8 transport line, sent without JSON quoting, followed by one newline.
These strings demonstrate malformed JSON; they never contain a literal newline.
The expected response is always a JSON object. Object-key order is immaterial;
array order and JSON value types are significant.

The opening request includes the complete snapshot and policy for that
conversation. The files under `/app/policies/samples` and
`/app/snapshots/samples` also provide standalone inputs. Paths in snapshots
describe that workspace, not files on the guard's own machine.

Run `/app/bin/check_examples --help` for the client interface. The client sends
only these conversations and compares the returned responses with their paired
objects.

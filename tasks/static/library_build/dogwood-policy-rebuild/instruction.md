# Reimplement the `dogwood` policy tool

Our AI agents call tools on our customers' behalf, and every one of those calls is authorized
against our policies, which are written in Dogwood: a policy language built on Cedar whose rules
can also look back over what an agent did before. Our policy authors, our CI, our replay job, our
policy store and our review tools all work through Dogwood's command-line tool, `dogwood`, and we
run the 1.2.0 build of it.

Our security review lets only code we wrote ourselves, apart from the libraries our team has
approved, into the path that authorizes our agents' calls, and asks for it to be written
clean-room, so that we can show where every line came from: the people who write it work only from
the published guide and from running the 1.2.0 build, and never read Dogwood's source code. Write
that implementation, in Rust, which we maintain next to the rest of our authorization code. It
takes over from the 1.2.0 build everywhere we use `dogwood`.

- The 1.2.0 build is installed as `dogwood`, execute-only, because the same rule covers it: you
  can run it as often as you like, but not read, copy or inspect the file, and you must not
  disassemble, trace or dump it. Learn what it does only from what it prints.
- Its guide and the guide's examples are in `/app/docs`. If the guide and the build differ, follow
  the build: it is what our tools run today.
- `/app/HANDOVER.md` says what our tools read of `dogwood`'s output, how a copy of your project
  reaches our release machines, and how our CI runs `dogwood`. All of it holds.

## What to deliver

`/app/dogwood-rebuild`: a Cargo project from which `cargo build --release --offline` builds a
binary named `dogwood` that does what the 1.2.0 build does: every command and option of the
command line, and all of the guide but the parts `/app/HANDOVER.md` puts out of scope. Our
policies use its features in every combination, with their corner cases and their errors. Your
`dogwood` must not call the 1.2.0 build: it replaces it, and will run where that build is not
installed.

## Switching over

When your implementation does all of the above, we point our CI, the replay job, the policy store,
the review page and the editors at it and retire the 1.2.0 build. Keep `/app/dogwood-rebuild`
building and runnable at all times.

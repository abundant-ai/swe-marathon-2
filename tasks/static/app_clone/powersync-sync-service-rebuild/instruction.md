# Fieldline: our own sync service for the field apps

Carrick Field Services runs 4,000 utility technicians on an offline-first work-order app built on
the PowerSync client SDK: React Native on their phones, `@powersync/node` on the depot laptops.
Today the apps sync through PowerSync Service 1.29.1, replicating from our Postgres 17 database.
Our regulator is moving us to an isolated on-premises estate where every server we run must be
code we own and maintain, built only on our approved runtime and package list. PowerSync's server
is not on that list, so we are replacing it with Fieldline, our own sync service. The installed
apps will not be re-released: they keep their client SDK and their sync configs, and must keep
working, unchanged, when we point them at Fieldline. Our deployment pipeline and our config editor
also depend on the service's config validation output, word for word and offset for offset.

Write Fieldline.

## Ground rules

- Clean room. Fieldline must be our own code, written without reading PowerSync's server code.
  Work from the documentation and from what PowerSync 1.29.1 does: the compatibility lab
  (`pslab`, see `/app/docs/LAB.md`) runs it on your inputs under a fixed quota. Do not read,
  copy, trace or take apart the lab's files or processes.
- Fieldline runs on Node.js 22 or Python 3.11 (your choice), with only the packages already
  installed offline in `/opt/kit/node/node_modules` and `/opt/kit/py` (our approved list), plus
  code you write. The Postgres 17 server tools (`/usr/lib/postgresql/17/bin`) are there for
  databases of your own while you work.

## What you have

- `/app/docs/COMPAT.md`: what Fieldline must do. Everything in it is a requirement.
- `/app/docs/LAB.md`: the lab and its quota.
- `/app/docs/powersync/`: the PowerSync documentation pages our team uses (Sync Streams, SQL,
  types, compatibility options, the protocol, checkpoint requests, client tokens).
- `/app/samples/`: twelve of our apps' schemas and sync configs, each with what PowerSync answered
  when the config was validated; six of them with an earlier draft one of our developers got
  wrong, and six with a lab recording of a session.
- `/opt/client/`: the shipped client SDK, unmodified, with a short example app.

## What to deliver

`/app/fieldline/start.sh` and everything it runs, in `/app/fieldline`: started as
`/app/docs/COMPAT.md` section 1 describes, it serves Fieldline, and `start.sh compact` compacts
its storage. It must not call PowerSync or the lab: it replaces them, and runs where neither
exists.

## Switching over

When Fieldline does all that `/app/docs/COMPAT.md` asks, we point the pipeline, the editor and
every installed app at it and retire PowerSync. Keep `/app/fieldline` runnable at all times.

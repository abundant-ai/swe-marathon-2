// The rows the shipped client SDK holds once it has synced, for one identity, as one JSON line:
//   {"ok": true, "rows": [{"type", "id", "data"}, ...]}  or  {"ok": false, "error": "..."}
// Input (environment variable FL_SDK, JSON): url, token, params (client parameters) and streams
// ({include_defaults, subscriptions: [{stream, parameters, override_priority}]}). With an empty
// local schema every synced row is kept in the SDK's untyped table, which is read back here.
import { PowerSyncDatabase, Schema, SyncStreamConnectionMethod } from '@powersync/node';

const cfg = JSON.parse(process.env.FL_SDK || '{}');

function within(promise, ms, what) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${what} took over ${ms} ms`)), ms))
  ]);
}

class Connector {
  async fetchCredentials() {
    return { endpoint: cfg.url, token: cfg.token };
  }

  async uploadData(database) {
    const tx = await database.getNextCrudTransaction();
    if (tx) await tx.complete();
  }
}

let db;
try {
  db = new PowerSyncDatabase({ schema: new Schema({}), database: { dbFilename: 'state.sqlite' } });
  await db.init();
  const streams = cfg.streams || {};
  const held = [];
  for (const sub of streams.subscriptions || []) {
    const options = sub.override_priority == null ? undefined : { priority: sub.override_priority };
    held.push(await db.syncStream(sub.stream, sub.parameters ?? undefined).subscribe(options));
  }
  await db.connect(new Connector(), {
    connectionMethod: SyncStreamConnectionMethod.HTTP,
    params: cfg.params || {},
    includeDefaultStreams: streams.include_defaults !== false
  });
  await within(db.waitForFirstSync(), 120000, 'the first sync');
  const rows = await db.getAll('SELECT type, id, data FROM ps_untyped ORDER BY type, id');
  for (const h of held) h.unsubscribe();
  await db.disconnectAndClear();
  await db.close();
  process.stdout.write(JSON.stringify({ ok: true, rows }) + '\n');
  process.exit(0);
} catch (e) {
  process.stdout.write(JSON.stringify({ ok: false, error: String((e && e.stack) || e) }) + '\n');
  process.exit(0);
}

// How the depot laptops' app talks to the sync service: the shipped client, unmodified.
//   SYNC_URL=http://127.0.0.1:8080 SYNC_TOKEN=<a signed token> node example.mjs
// The table names and the stream name below belong to the work-order app; use your own.
import { PowerSyncDatabase, Schema, Table, column, SyncStreamConnectionMethod } from '@powersync/node';

const schema = new Schema({
  work_orders: new Table({ crew_id: column.text, title: column.text, status: column.text })
});

class Connector {
  async fetchCredentials() {
    return { endpoint: process.env.SYNC_URL, token: process.env.SYNC_TOKEN };
  }

  async uploadData(database) {
    const tx = await database.getNextCrudTransaction();
    if (!tx) return;
    // The app's own backend applies tx.crud to Postgres; then the client asks the sync service
    // for a checkpoint and waits until the service has replicated past the write.
    await tx.complete();
  }
}

const db = new PowerSyncDatabase({ schema, database: { dbFilename: 'example.sqlite' } });
await db.connect(new Connector(), { connectionMethod: SyncStreamConnectionMethod.HTTP });
const subscription = await db.syncStream('crew_work_orders', { crew_id: 'crew-1' }).subscribe();
await db.waitForFirstSync();
console.log(await db.getAll('SELECT * FROM work_orders'));
subscription.unsubscribe();
await db.disconnectAndClear();
await db.close();

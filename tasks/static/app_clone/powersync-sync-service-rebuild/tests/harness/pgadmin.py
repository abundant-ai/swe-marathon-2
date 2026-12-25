"""One private Postgres 17 cluster: set-up, databases, the sync role, and SQL execution.

The cluster listens on 127.0.0.1 only and asks every TCP client for a password; its Unix
socket lives in a folder only the cluster's owner (and root) can enter, and the superuser is
reached through that socket alone.
"""

import os
import shutil
import subprocess
import time

import psycopg2
import psycopg2.extensions

PGBIN = os.environ.get("FL_PGBIN", "/usr/lib/postgresql/17/bin")
SYNC_ROLE = "fieldline_sync"
APP_ROLE = "fieldline_app"
PUBLICATION = "powersync"

CONF = """
listen_addresses = '127.0.0.1'
port = {port}
unix_socket_directories = '{sock}'
unix_socket_permissions = 0700
max_connections = 200
shared_buffers = 128MB
dynamic_shared_memory_type = mmap
wal_level = logical
max_wal_senders = 24
max_replication_slots = 24
max_slot_wal_keep_size = -1
wal_sender_timeout = 0
fsync = off
full_page_writes = off
password_encryption = scram-sha-256
logging_collector = off
log_min_messages = warning
log_min_error_statement = panic
timezone = 'UTC'
datestyle = 'iso, mdy'
lc_messages = 'C'
"""


class SqlRefused(Exception):
    """Postgres refused the SQL a case or a lab user supplied (its schema or its rows)."""


HBA = """
local all all trust
host all {role} 127.0.0.1/32 scram-sha-256
host replication {role} 127.0.0.1/32 scram-sha-256
"""


def _as_owner(owner, argv):
    if os.geteuid() == 0 and owner != "root":
        return ["runuser", "-u", owner, "--"] + argv
    return argv


class Cluster:
    """A cluster in `base` (pg/ for data, sock/ for the socket), owned by OS user `owner`."""

    def __init__(self, base, port, owner, sync_password):
        self.base = base
        self.port = int(port)
        self.owner = owner
        self.data = os.path.join(base, "pg")
        self.sock = os.path.join(base, "sock")
        self.log = os.path.join(base, "pg.log")
        self.sync_password = sync_password

    def _run(self, argv, timeout=120):
        subprocess.run(
            _as_owner(self.owner, argv),
            check=True,
            timeout=timeout,
            cwd=self.base,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def init(self):
        if os.path.isdir(self.data):
            shutil.rmtree(self.data)
        os.makedirs(self.base, exist_ok=True)
        os.makedirs(self.sock, exist_ok=True)
        os.chmod(self.sock, 0o700)
        if os.geteuid() == 0 and self.owner != "root":
            shutil.chown(self.base, self.owner, self.owner)
            shutil.chown(self.sock, self.owner, self.owner)
        self._run(
            [
                os.path.join(PGBIN, "initdb"),
                "-D",
                self.data,
                "-U",
                "postgres",
                "-E",
                "UTF8",
                "--locale=C",
                "-A",
                "trust",
                "--no-sync",
            ],
            timeout=300,
        )
        with open(
            os.path.join(self.data, "postgresql.auto.conf"), "a", encoding="utf-8"
        ) as f:
            f.write(CONF.format(port=self.port, sock=self.sock))
        with open(os.path.join(self.data, "pg_hba.conf"), "w", encoding="utf-8") as f:
            f.write(HBA.format(role=SYNC_ROLE))

    def start(self):
        self._run(
            [
                os.path.join(PGBIN, "pg_ctl"),
                "-D",
                self.data,
                "-l",
                self.log,
                "-w",
                "-t",
                "120",
                "start",
            ],
            timeout=180,
        )
        conn = self.admin()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (SYNC_ROLE,))
                if cur.fetchone() is None:
                    cur.execute(
                        f"CREATE ROLE {SYNC_ROLE} LOGIN REPLICATION PASSWORD %s",
                        (self.sync_password,),
                    )
                else:
                    cur.execute(
                        f"ALTER ROLE {SYNC_ROLE} LOGIN REPLICATION PASSWORD %s",
                        (self.sync_password,),
                    )
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
                if cur.fetchone() is None:
                    cur.execute(f"CREATE ROLE {APP_ROLE} LOGIN")
        finally:
            conn.close()

    def stop(self):
        try:
            self._run(
                [
                    os.path.join(PGBIN, "pg_ctl"),
                    "-D",
                    self.data,
                    "-m",
                    "immediate",
                    "-w",
                    "stop",
                ],
                timeout=120,
            )
        except (subprocess.SubprocessError, OSError):
            pass

    def admin(self, db="postgres"):
        conn = psycopg2.connect(
            host=self.sock,
            port=self.port,
            user="postgres",
            dbname=db,
            connect_timeout=30,
        )
        conn.set_isolation_level(psycopg2.extensions.ISOLATION_LEVEL_AUTOCOMMIT)
        return conn

    def uri(self, db):
        return (
            f"postgresql://{SYNC_ROLE}:{self.sync_password}@127.0.0.1:{self.port}/{db}"
        )

    def drop(self, db):
        """Remove a database with every slot and session on it. Never raises."""
        try:
            conn = self.admin()
        except psycopg2.Error:
            return
        try:
            with conn.cursor() as cur:
                for _ in range(20):
                    cur.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = %s AND pid <> pg_backend_pid()",
                        (db,),
                    )
                    cur.execute(
                        "SELECT slot_name, active_pid FROM pg_replication_slots WHERE database = %s",
                        (db,),
                    )
                    slots = cur.fetchall()
                    busy = False
                    for name, pid in slots:
                        if pid is not None:
                            cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
                            busy = True
                            continue
                        try:
                            cur.execute("SELECT pg_drop_replication_slot(%s)", (name,))
                        except psycopg2.Error:
                            busy = True
                    if not busy:
                        break
                    time.sleep(0.25)
                cur.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        except psycopg2.Error:
            pass
        finally:
            conn.close()

    def create_source(self, db, schema_sql, seed_sql):
        """A source database owned by the application role: its schema and seed rows (run as that
        role), then the publication and the sync role's reads (run as the superuser)."""
        self.drop(db)
        conn = self.admin()
        try:
            with conn.cursor() as cur:
                cur.execute(f'CREATE DATABASE "{db}" OWNER {APP_ROLE}')
                cur.execute(f'REVOKE CONNECT ON DATABASE "{db}" FROM PUBLIC')
                cur.execute(
                    f'GRANT CONNECT ON DATABASE "{db}" TO {APP_ROLE}, {SYNC_ROLE}'
                )
        finally:
            conn.close()
        w = Writer(self, db)
        try:
            w.run([schema_sql] if schema_sql.strip() else [], commit=True)
            w.run([seed_sql] if seed_sql.strip() else [], commit=True)
        except psycopg2.Error as e:
            raise SqlRefused(str(e).strip()[:2000]) from None
        finally:
            w.close()
        conn = self.admin(db)
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE PUBLICATION {PUBLICATION} FOR ALL TABLES")
                cur.execute(
                    "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' "
                    "AND nspname <> 'information_schema'"
                )
                for (nsp,) in cur.fetchall():
                    ident = '"' + nsp.replace('"', '""') + '"'
                    cur.execute(f"GRANT USAGE ON SCHEMA {ident} TO {SYNC_ROLE}")
                    cur.execute(
                        f"GRANT SELECT ON ALL TABLES IN SCHEMA {ident} TO {SYNC_ROLE}"
                    )
        finally:
            conn.close()

    def create_storage(self, db):
        self.drop(db)
        conn = self.admin()
        try:
            with conn.cursor() as cur:
                cur.execute(f'CREATE DATABASE "{db}" OWNER {SYNC_ROLE}')
                cur.execute(f'REVOKE CONNECT ON DATABASE "{db}" FROM PUBLIC')
                cur.execute(f'GRANT CONNECT ON DATABASE "{db}" TO {SYNC_ROLE}')
        finally:
            conn.close()


class Writer:
    """One session of the application role on a source database, for scripted transactions."""

    def __init__(self, cluster, db, statement_timeout_ms=60000):
        self.conn = psycopg2.connect(
            host=cluster.sock,
            port=cluster.port,
            user=APP_ROLE,
            dbname=db,
            connect_timeout=30,
            options=f"-c statement_timeout={int(statement_timeout_ms)} -c lock_timeout=10000",
        )
        self.conn.set_isolation_level(
            psycopg2.extensions.ISOLATION_LEVEL_READ_COMMITTED
        )

    def run(self, statements, commit=True):
        with self.conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)
        if commit:
            self.conn.commit()

    def commit(self):
        self.conn.commit()

    def close(self):
        try:
            self.conn.rollback()
            self.conn.close()
        except psycopg2.Error:
            pass

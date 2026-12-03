"""A lane: one private Postgres cluster plus one service port, used for one session at a time."""

import itertools
import os
import pwd
import secrets
import shutil
import time

from . import pgadmin, service, wire

AUDIENCE = "fieldline"


class Lane:
    def __init__(
        self,
        index,
        base,
        argv,
        user=None,
        pg_owner="postgres",
        pg_port=None,
        svc_port=None,
        extra_env=None,
    ):
        self.index = index
        self.base = os.path.join(base, f"lane{index}")
        self.argv = list(argv)
        self.user = user
        self.extra_env = dict(extra_env or {})
        self.cluster = pgadmin.Cluster(
            os.path.join(self.base, "db"),
            pg_port or 55400 + index * 10,
            pg_owner,
            secrets.token_hex(16),
        )
        self.port = svc_port or 56400 + index * 10
        self.kid = "fieldline-" + secrets.token_hex(4)
        self.secret = wire.b64u(secrets.token_bytes(32))
        self.admin_token = secrets.token_hex(24)
        self.endpoint = wire.Endpoint(
            self.port, self.admin_token, self.secret, self.kid, AUDIENCE
        )
        self.counter = itertools.count(1)

    def setup(self):
        os.makedirs(self.base, exist_ok=True)
        os.chmod(self.base, 0o711)
        self.cluster.init()
        self.cluster.start()

    def teardown(self):
        self.cluster.stop()

    def settings(self, src, st, storage_dir, config_path):
        return {
            "FIELDLINE_PORT": str(self.port),
            "FIELDLINE_SOURCE_URI": self.cluster.uri(src),
            "FIELDLINE_STORAGE_URI": self.cluster.uri(st),
            "FIELDLINE_STORAGE_DIR": storage_dir,
            "FIELDLINE_SYNC_CONFIG": config_path,
            "FIELDLINE_JWT_KID": self.kid,
            "FIELDLINE_JWT_SECRET": self.secret,
            "FIELDLINE_JWT_AUDIENCE": AUDIENCE,
            "FIELDLINE_ADMIN_TOKEN": self.admin_token,
        }

    def run(self, schema_sql, seed_sql, config_text, fn, ready_timeout=60.0):
        """Fresh source and storage databases, the service started on them, then fn(ctx).

        Returns fn's result, or {"error": ..., "refused": "sql" | "start"} when Postgres refused
        the schema or rows, or the service did not start. Never leaves the service, its databases
        or its folder behind."""
        n = next(self.counter)
        src = f"src_{self.index}_{n}"
        st = f"st_{self.index}_{n}"
        rundir = os.path.join(self.base, f"run{n}")
        storage = os.path.join(rundir, "storage")
        svc = None
        try:
            try:
                self.cluster.create_source(src, schema_sql, seed_sql)
            except pgadmin.SqlRefused as e:
                return {"error": f"the source SQL was refused: {e}", "refused": "sql"}
            self.cluster.create_storage(st)
            os.makedirs(storage)
            os.chmod(rundir, 0o755)
            cfg = os.path.join(rundir, "sync-config.yaml")
            with open(cfg, "w", encoding="utf-8", newline="") as f:
                f.write(config_text)
            os.chmod(cfg, 0o644)
            if self.user is not None and os.geteuid() == 0:
                pw = pwd.getpwnam(self.user)
                os.chown(storage, pw.pw_uid, pw.pw_gid)
            os.chmod(storage, 0o700)
            settings = self.settings(src, st, storage, cfg)
            svc = service.Service(
                self.argv,
                settings,
                storage,
                self.endpoint,
                user=self.user,
                extra_env=self.extra_env,
            )
            t0 = time.monotonic()
            ok, note = svc.start(ready_timeout)
            if not ok:
                return {"error": f"service did not start: {note}", "refused": "start"}
            ctx = {
                "service": svc,
                "endpoint": self.endpoint,
                "cluster": self.cluster,
                "db": src,
                "started": t0,
                "ready_s": note,
            }
            return fn(ctx)
        finally:
            if svc is not None:
                svc.stop()
            elif self.user is not None:
                service.kill_user(self.user)
            self.cluster.drop(src)
            self.cluster.drop(st)
            shutil.rmtree(rundir, ignore_errors=True)

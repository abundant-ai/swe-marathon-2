"""Starting the platform's Envoy proxies from the stated bootstrap, and reading their admin endpoint.

Every proxy runs the official Envoy binary with the bootstrap below. Its admin endpoint listens on a
unix socket in a folder only the lab can open; nothing else of the proxy is reachable except the
listeners the control plane configures.
"""

import http.client
import os
import re
import socket
import subprocess
import time
import urllib.parse

ENVOY_BIN = os.environ.get("PORTLAB_ENVOY", "/opt/envoy/bin/envoy")

BOOTSTRAP = """\
node:
  id: {node_id}
  cluster: {cluster}
admin:
  address:
    pipe:
      path: {admin_sock}
      mode: 384
layered_runtime:
  layers:
  - name: global_config
    static_layer:
      envoy.reloadable_features.oauth2_legacy_cbc_decrypt_compat: false
      envoy.reloadable_features.oauth2_use_gcm_encryption: true
      re2.max_program_size.error_level: 4294967295
      re2.max_program_size.warn_level: 1000
dynamic_resources:
  ads_config:
    api_type: DELTA_GRPC
    transport_api_version: V3
    grpc_services:
    - envoy_grpc:
        cluster_name: xds_cluster
    set_node_on_first_message_only: true
  lds_config:
    ads: {{}}
    initial_fetch_timeout: 0s
    resource_api_version: V3
  cds_config:
    ads: {{}}
    initial_fetch_timeout: 0s
    resource_api_version: V3
static_resources:
  clusters:
  - name: xds_cluster
    type: STATIC
    connect_timeout: 1s
    load_assignment:
      cluster_name: xds_cluster
      endpoints:
      - lb_endpoints:
        - endpoint:
            address:
{xds_address}
    typed_extension_protocol_options:
      envoy.extensions.upstreams.http.v3.HttpProtocolOptions:
        "@type": type.googleapis.com/envoy.extensions.upstreams.http.v3.HttpProtocolOptions
        explicit_http_config:
          http2_protocol_options:
            connection_keepalive:
              interval: 30s
              timeout: 5s
overload_manager:
  refresh_interval: 0.25s
  resource_monitors:
  - name: envoy.resource_monitors.global_downstream_max_connections
    typed_config:
      "@type": type.googleapis.com/envoy.extensions.resource_monitors.downstream_connections.v3.DownstreamConnectionsConfig
      max_active_downstream_connections: 50000
"""


def node_id_for(index, cluster):
    return "proxy-{}-{}".format(
        index, re.sub(r"[^A-Za-z0-9]+", "-", cluster).strip("-")
    )


def render_bootstrap(node_id, cluster, admin_sock, xds_addr):
    """xds_addr is `host:port`, or `unix:<path>` for a control plane on a unix socket."""
    pad = " " * 14
    if xds_addr.startswith("unix:"):
        address = f"{pad}pipe:\n{pad}  path: {xds_addr[len('unix:') :]}"
    else:
        host, port = xds_addr.rsplit(":", 1)
        address = (
            f"{pad}socket_address:\n{pad}  address: {host}\n"
            f"{pad}  port_value: {int(port)}"
        )
    return BOOTSTRAP.format(
        node_id=node_id,
        cluster=f'"{cluster}"',
        admin_sock=admin_sock,
        xds_address=address,
    )


def spawn_options(run_as, umask=None):
    """Popen options for a child in a session of its own, run as (uid, gid) when given."""
    opts = {"start_new_session": True}
    if run_as is not None:
        opts.update(user=run_as[0], group=run_as[1], extra_groups=[])
    if umask is not None:
        opts["umask"] = umask
    return opts


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout=3.0):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


class Proxy:
    def __init__(self, index, cluster, workdir, xds_addr, run_as=None):
        self.index = index
        self.cluster = cluster
        self.node_id = node_id_for(index, cluster)
        self.workdir = workdir
        self.admin_sock = os.path.join(workdir, f"admin-{index}.sock")
        self.bootstrap_path = os.path.join(workdir, f"bootstrap-{index}.yaml")
        self.log_path = os.path.join(workdir, f"envoy-{index}.log")
        self.xds_addr = xds_addr
        self.run_as = run_as
        self.proc = None

    def start(self):
        with open(self.bootstrap_path, "w", encoding="utf-8") as h:
            h.write(
                render_bootstrap(
                    self.node_id, self.cluster, self.admin_sock, self.xds_addr
                )
            )
        args = [
            ENVOY_BIN,
            "-c",
            self.bootstrap_path,
            "--disable-hot-restart",
            "--concurrency",
            "2",
            "--log-level",
            "warn",
            "--log-path",
            self.log_path,
            "--service-cluster",
            self.cluster,
            "--service-node",
            self.node_id,
            "--drain-time-s",
            "1",
            "--drain-strategy",
            "immediate",
        ]
        self.proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **spawn_options(self.run_as),
        )

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def admin_get(self, path, timeout=3.0):
        conn = _UnixHTTP(self.admin_sock, timeout=timeout)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", "replace")
        except http.client.HTTPException as e:
            raise OSError(f"admin endpoint: {type(e).__name__}") from e
        finally:
            conn.close()

    def wait_up(self, deadline):
        """Wait until the proxy runs and its admin endpoint answers. A proxy stays in its
        initialising state until the control plane has served it, which is not waited for here."""
        while time.monotonic() < deadline:
            if not self.alive():
                return False
            try:
                code, _ = self.admin_get("/ready", timeout=1.0)
                if code in (200, 503):
                    return True
            except OSError:
                pass
            time.sleep(0.05)
        return False

    def counters(self):
        """The counters the lab watches to decide that a proxy has settled."""
        code, body = self.admin_get(
            "/stats?filter="
            + urllib.parse.quote(
                r"(listener_manager|cluster_manager|control_plane|\.rds\.)"
            )
        )
        if code != 200:
            return None
        vals = {}
        for line in body.splitlines():
            name, _, value = line.partition(": ")
            value = value.strip()
            if value.isdigit():
                vals[name.strip()] = int(value)
        warming = vals.get("listener_manager.total_listeners_warming", 0) + vals.get(
            "cluster_manager.warming_clusters", 0
        )
        updates = sum(
            v
            for k, v in vals.items()
            if k.endswith((".update_success", ".update_attempt"))
        )
        rejected = sum(v for k, v in vals.items() if k.endswith(".update_rejected"))
        connected = vals.get("control_plane.connected_state", 0)
        return {
            "warming": warming,
            "updates": updates,
            "rejected": rejected,
            "connected": connected,
        }

    def downstream_requests(self):
        code, body = self.admin_get(
            "/stats?filter="
            + urllib.parse.quote(r"(downstream_rq_total|downstream_cx_total)$")
        )
        total = 0
        if code == 200:
            for line in body.splitlines():
                name, _, value = line.partition(": ")
                value = value.strip()
                if value.isdigit() and (
                    name.startswith("http.")
                    and name.endswith("downstream_rq_total")
                    or name.startswith("tcp.")
                    and name.endswith("downstream_cx_total")
                ):
                    total += int(value)
        return total

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, 15)
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, 9)
                except OSError:
                    pass
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass


def settle(proxies, deadline, quiet_s=0.6):
    """Wait until every running proxy is connected, has nothing warming, and its update counters
    have not moved for `quiet_s` seconds. Returns True when settled before the deadline."""
    last = None
    stable_since = None
    while time.monotonic() < deadline:
        snap = []
        ok = True
        for p in proxies:
            if not p.alive():
                snap.append(None)
                continue
            try:
                c = p.counters()
            except OSError:
                c = None
            if c is None or c["warming"] or not c["connected"]:
                ok = False
            snap.append(None if c is None else (c["updates"], c["rejected"]))
        now = time.monotonic()
        if ok and snap == last:
            if stable_since is None:
                stable_since = now
            elif now - stable_since >= quiet_s:
                return True
        else:
            stable_since = None
        last = snap
        time.sleep(0.1)
    return False

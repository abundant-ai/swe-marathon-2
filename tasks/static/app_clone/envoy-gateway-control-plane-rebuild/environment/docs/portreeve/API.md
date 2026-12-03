# Portreeve: interfaces

## 1. Environment

The depot platform starts `/app/portreeve/start.sh` with its working directory set to `/app/portreeve`, as an unprivileged user, with this environment and nothing else of note:

| Variable | Value |
| --- | --- |
| `PORTREEVE_RESOURCES` | Path of a symbolic link to the current revision's folder (section 2) |
| `PORTREEVE_XDS` | `host:port` on which Portreeve serves delta ADS to the proxies, plaintext gRPC (HTTP/2), currently `127.0.0.1:17000` |
| `PORTREEVE_API` | `host:port` on which Portreeve serves the HTTP API of section 3, currently `127.0.0.1:17001` |
| `PORTREEVE_DATA` | An empty folder Portreeve may write to, also `HOME`; `TMPDIR` points inside it |
| `PATH` | `/usr/local/bin:/usr/bin:/bin` |

`start.sh` keeps running for as long as Portreeve runs. When it exits, the platform treats Portreeve as stopped. A Portreeve process starts with an empty data folder and serves one depot from then on.

On a depot host `/app/portreeve` is read-only and owned by another user; `PORTREEVE_DATA` is the only place Portreeve may write. The platform caps the user's processes and threads at 4,096 and any one file at 2 GiB.

## 2. Revisions

`PORTREEVE_RESOURCES` is a symbolic link. Its target is a folder that holds the depot's complete set of resource files (`*.yaml`, read as SCOPE.md describes) and a file named `REVISION`, which contains the revision number in decimal followed by a newline. Revision numbers start at 1 and increase by one with every change.

- The platform writes each revision into a new folder and then switches the link in one atomic rename. Read `REVISION` and the files from the link's target once per revision. A revision's folder never changes after the link points at it.
- Revision 1 is in place before `start.sh` runs. Later revisions arrive while Portreeve runs, at least a few seconds apart.
- Files in a revision have already passed the CRD schemas in `/app/docs/crds/`, including their validation rules. Every revision is the full set of files, not a difference from the previous one.
- `REVISION` is not a resource file.

## 3. HTTP API (`PORTREEVE_API`)

Both endpoints answer `GET` with `200` and a JSON body.

### `GET /v1/sync`

`{"revision": N}`, where N is the highest revision for which Portreeve has finished its work, or `0` before the first. Finished means that the statuses for revision N are what `/v1/statuses` returns, and that every proxy connected to Portreeve has been sent its complete configuration for revision N.

The platform waits for `/v1/sync` to report a revision before it relies on it. For revision 1 the platform waits at most 45 seconds after starting `start.sh`, or 120 seconds for a depot of the size in section 7. After that it proceeds without Portreeve. Once `/v1/sync` reports N, the platform waits until every proxy reports that nothing is warming and its update counters have been still for about half a second, for at most 15 seconds.

### `GET /v1/statuses`

```json
{
  "revision": 3,
  "resources": [
    {"kind": "Gateway", "namespace": "edge-ridge12", "name": "gw-dock",
     "status": {"conditions": [...], "listeners": [...]}},
    {"kind": "HTTPRoute", "namespace": "team-yard", "name": "route-tally",
     "status": {"parents": [...]}},
    {"kind": "GatewayClass", "namespace": "", "name": "depot",
     "status": {"conditions": [...]}}
  ]
}
```

Each entry is one resource of the current revision together with the `status` Envoy Gateway would write for it. The status uses the same field names and shapes as the Kubernetes API objects. STATUS.md defines exactly which parts are read: conditions, listeners, route parents and policy ancestors. Leave out any resource that has no status. `lastTransitionTime` and `observedGeneration` may be present or absent; neither is read. Resources may be in any order. Cluster-scoped resources (GatewayClass) have an empty namespace.

## 4. Proxies

The platform, not Portreeve, starts the proxies, and it decides the set from the files of revision 1:

- one proxy for each Gateway whose GatewayClass names the controller `gateway.envoyproxy.io/gatewayclass-controller`, except that
- all Gateways of a class whose EnvoyProxy (the class's `parametersRef`) sets `mergeGateways: true` share one proxy.

A proxy's `node.cluster` is `<namespace>/<name>` of its Gateway, or, for a merged class, the class name. Its `node.id` is unique per proxy; do not rely on its format. The set of proxies does not change while Portreeve runs: within one depot run, Gateways and GatewayClasses are never added or removed.

Every proxy runs the official Envoy 1.40.2 binary (`/opt/envoy/bin/envoy`) with `--concurrency 2` and this bootstrap. `lab bootstrap` prints it:

```yaml
node:
  id: <unique per proxy>
  cluster: <namespace/name of the Gateway, or the merged class name>
admin:
  address:
    pipe:
      path: <a socket only the platform can open>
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
  lds_config: {ads: {}, initial_fetch_timeout: 0s, resource_api_version: V3}
  cds_config: {ads: {}, initial_fetch_timeout: 0s, resource_api_version: V3}
static_resources:
  clusters:
  - name: xds_cluster   # STATIC, to PORTREEVE_XDS, HTTP/2 with 30 s keepalive
overload_manager:
  refresh_interval: 0.25s
  resource_monitors:
  - name: envoy.resource_monitors.global_downstream_max_connections
    # max_active_downstream_connections: 50000
```

Proxies dial `PORTREEVE_XDS` and speak delta ADS (`envoy.service.discovery.v3.AggregatedDiscoveryService/DeltaAggregatedResources`). A proxy may connect before Portreeve listens, may reconnect at any time, and reports what it already has in `initial_resource_versions` when it does. Listeners bind each Gateway listener's own port on all addresses, unshifted. Proxies run as an unprivileged user.

## 5. Backends and ports

- Services in the depots are `Backend` resources (`gateway.envoyproxy.io/v1alpha1`) whose endpoints are IP addresses on the loopback network, such as `127.0.0.1:25103`. gRPC services declare `appProtocols: [gateway.envoyproxy.io/h2c]`.
- Gateway listener ports are 1024 or above. Ports 8081, 17000-17001, 18000-18002 and 19000-19002 are never used by Gateway listeners or backends in the customer's files.
- Portreeve serves the proxies and the platform only on `PORTREEVE_XDS` and `PORTREEVE_API`. Any port its own internal processes need is taken from 8081, 18000-18002 and 19000-19002.

## 6. Live changes

When revision N+1 arrives:

- **No failures.** A request to a route that revision N+1 does not change must not fail while the change is applied. That means no 5xx produced by a proxy, no refused or reset connection, and no different backend.
- **No rejections.** A proxy must never be sent a configuration it rejects (a NACK).
- **Served within 10 seconds.** Within 10 seconds of the link switching to N+1, `/v1/sync` reports N+1 and the proxies serve N+1's behaviour for every route that changed.
- **Statuses.** `/v1/statuses` reflects N+1 once `/v1/sync` reports it.

## 7. Scale and memory

- A depot has up to 2,500 routes, 40 Gateways, 4 GatewayClasses (some merged) and 150 policies. From the moment `start.sh` starts, Portreeve reports revision 1 on `/v1/sync` within 120 seconds, with every proxy configured.
- Portreeve's processes together never exceed 2 GiB resident memory. A Portreeve over that limit is stopped.

## 8. The integration lab (`lab`)

A world folder holds `world.json` and either `resources/` (one revision) or `revisions/1/`, `revisions/2/`, and so on (one folder per revision). The shipped recordings in `/app/docs/recordings/` show the format.

- `world.json` lists the echo backends, each with an `id`, a `kind` (`http`, `grpc`, `tls`, `tcp`) and a `port`; a `tls` backend also carries its `cert` and `key`. It also lists the `requests`, each with an `id`, `proto` (`http`, `https`, `grpc`, `tls`, `tcp`), `port`, `host`, `path`, `method` and `headers`, and optionally `sni`, `repeat`, `lab` controls and `wait_ms`. For a world with several revisions, each later revision has a `steps` entry with its `checks` (requests sent after that revision), and `load` lists the requests sent steadily throughout.
- Echo backends answer with a signed copy of what they received. A request steers its backend with the `lab` field: `status` (answer with this status code), `fail` (`"503x2"`: answer 503 to the first two arrivals of this request, then 200) and `delay_ms`.
- `lab run WORLD` starts Portreeve from `/app/portreeve/start.sh` in a fresh data folder, starts the backends and the proxies, waits as section 3 describes, reads `/v1/statuses`, sends the requests in order and prints the status entries and one outcome per request.
- `lab diff RECORDING` does the same for a shipped recording and lists every status entry and every request outcome that differs from it, compared as STATUS.md and TRAFFIC.md describe.
- `lab proxies WORLD` prints the proxy set of section 4. `lab bootstrap` prints the bootstrap.

A request outcome has these fields:

- `code`: the HTTP status, a gRPC status such as `grpc:OK`, `ok` for a TCP exchange, or how the connection ended (`refused`, `reset`, `timeout`, `tls-failed`).
- `backend`: the echo backend that answered, if one did.
- `seen`: the method, path, host and headers that backend received.
- `resp`: the response headers.
- `body`: the body of any answer that did not come from a backend.
- `cert`: a fingerprint of the certificate the client was shown.
- `arrivals`: how many times each backend received the request, retries and mirrors included.

## 9. The vendor sandbox (`egsandbox`)

`egsandbox apply WORLD` runs a world, in the same folder layout, against Envoy Gateway v1.10.0 in standalone mode with the same proxies, bootstrap and lab. It prints what the reference published and how its proxies answered. Condition messages are shown only where they are among the messages listed in STATUS.md. `egsandbox status` shows the quota left.

The vendor's session quota:

- 20 applications per session. A world with k revisions costs k applications, whether or not the sandbox can finish it.
- Each revision has at most 40 resources and 4 Gateways. A world has at most 20 backends and 100 requests, repeats included; a request repeats at most 100 times, waits at most 8 seconds and pauses at most 2 seconds.
- A world may hold only the kinds and fields SCOPE.md lists. Backend endpoints are loopback addresses, and no listener, backend or request uses a port below 1024 or one of the ports section 5 reserves.
- A world that breaks any of these rules is refused before it runs, and a refused world costs nothing. So is a world sent while another process holds a port the sandbox's Envoy Gateway needs (8081 and 18000-18002).
- Applications run one at a time, for at most 2 minutes each.
- The sandbox's proxies serve only the sandbox. If requests from outside the sandbox reach them while a world runs, nothing of that application is shown, and every 100 such requests (or part of 100) cost 5 more applications.
- Only the published conditions, the listed messages and the request outcomes come back. No logs, proxy configuration or timings.

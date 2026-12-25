# Portreeve: the request

## Who we are

Marrowbrook Freight runs about 140 depots. Every depot has one edge host. On it, Envoy proxies front the depot's yard, dock and telematics services, and each service is reached through a Gateway API route. About thirty platform and product teams own the resource files: Gateway API objects (GatewayClass, Gateway, HTTPRoute, GRPCRoute, TLSRoute, TCPRoute, ReferenceGrant) and Envoy Gateway objects (EnvoyProxy, Backend, HTTPRouteFilter, BackendTrafficPolicy, ClientTrafficPolicy, SecurityPolicy). The files reach each depot host through GitOps.

Today Envoy Gateway v1.10.0 runs on every depot host in standalone mode: the file provider reads the files and the host infrastructure provider runs the proxies. Its documentation marks standalone mode experimental, and Marrowbrook cannot run an experimental control plane at the depots for much longer.

## What we want

Portreeve is our own control plane. It is a drop-in replacement for Envoy Gateway v1.10.0 in that role:

- **Same files.** It reads the files exactly as they are written today. SCOPE.md lists what they contain and how they are read.
- **Same statuses.** It publishes, for every resource, the status Envoy Gateway v1.10.0 publishes for the same files. The change-safety tooling blocks or allows a rollout on those conditions: their types, statuses and reasons, and the text of the messages STATUS.md lists. A resource that Envoy Gateway leaves without a status stays without one.
- **Same traffic.** The proxies are the same unmodified Envoy 1.40.2 binary. Portreeve serves them over delta ADS a configuration under which every request a depot sees is handled as it is today. That covers the backend that answers, the method, path, host and headers that backend receives, the response headers and bodies, redirects, rewrites, mirrors, local replies, rate limits, retries, timeouts, faults, CORS, and authentication and authorization decisions.
- **Live changes.** When a team's change lands, the new behaviour is served within seconds. A request to a route the change does not touch never fails while the change is applied.
- **Health routes first.** The files of every production depot carry plain health routes: hostnames that start with `health.`, and the paths `/healthz` and `/ready`. The rollout tooling probes them before anything else. If none of them answers as it does today, the depot is rolled back, and nothing else Portreeve does there matters.
- **Depot size.** The largest depots have about 2,500 routes, 40 Gateways and 150 policies. API.md gives the time and memory limits.

## Deliverable

`/app/portreeve/start.sh` starts Portreeve in the foreground. Everything it needs lives under `/app/portreeve`.

A depot host provides:

- Python 3.12 with grpcio, PyYAML and the standard library;
- `/bin/sh` and `bash`;
- the environment API.md describes.

It has no Go toolchain, no network access and no writable place except Portreeve's data folder, which is given in `PORTREEVE_DATA`. Ship compiled programs, not sources that need a build step at start-up.

Portreeve must be self-contained. The vendor sandbox you can use here does not exist on a depot host. Portreeve must not contact it, and must not depend on anything outside `/app/portreeve` other than what the depot host provides.

## Constraints

- Portreeve serves the proxies and the platform only on the two addresses in `PORTREEVE_XDS` and `PORTREEVE_API` (API.md, section 5, lists the ports its internal processes may use).
- Portreeve is Marrowbrook's own program. It must not include or run Envoy Gateway's code, and its own Go packages are not published under `github.com/envoyproxy/gateway`.
- It never changes the files it is given.
- It runs as an unprivileged user. Its processes together stay at or under 2 GiB resident memory.
- It must not need the proxies' admin interface. The platform keeps that interface to itself.

## What you have here

- The Envoy Gateway v1.10 documentation (`/app/docs/envoy-gateway/`), the Gateway API v1.6.1 site and GEPs (`/app/docs/gateway-api/`), and the CRDs (`/app/docs/crds/`).
- Recordings of depot configurations made against Envoy Gateway v1.10.0 (`/app/docs/recordings/`).
- The integration lab (`lab`) and the vendor sandbox (`egsandbox`), both described in API.md.
- Go 1.27.3 with an offline module cache (`/opt/go-modules` lists it) and Python 3.12.

Keep `/app/portreeve` runnable at all times. Whatever is there when you stop is what goes to the depots.

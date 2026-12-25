Marrowbrook Freight runs about 140 depots. Every depot has one edge host on which Envoy proxies sit in front of the yard, dock and telematics services. Envoy Gateway v1.10 configures those proxies today, in its standalone mode: it reads Gateway API and Envoy Gateway resource files that about thirty platform and product teams own and ship by GitOps, publishes a status for every resource, and serves the proxies their configuration.

Envoy Gateway's upstream documentation calls standalone mode experimental and not for production use, so Marrowbrook wants its own supported control plane. We are asking you to build it. Its name is Portreeve.

Portreeve replaces Envoy Gateway v1.10.0 on the depot hosts without changing anything else. It reads the same files and publishes the same statuses, which the change-safety tooling reads to gate rollouts, with the same condition types, statuses and reasons. It configures the same unmodified Envoy proxies, so every team's traffic behaves exactly as it does today. No team should have to rewrite or re-certify a single file.

What to deliver: `/app/portreeve/start.sh`. It runs Portreeve in the foreground with the environment the depot platform provides. Put everything it needs under `/app/portreeve`, built and ready to run. A depot host has Python 3.12 with grpcio and PyYAML, and the Envoy binary the proxies run. It has no Go toolchain and no network access.

The requirements are in five documents under `/app/docs/portreeve/`:

- `REQUEST.md`: the request, the deliverable and the constraints.
- `API.md`: the environment variables, the revision handshake, the status document, the proxies and their bootstrap, delta ADS, ports, scale, memory and live changes.
- `SCOPE.md`: the resource kinds and fields the customer's files use, and how files are read.
- `STATUS.md`: the shape of every status, the condition types and reasons, and the messages that must match word for word.
- `TRAFFIC.md`: the data-path behaviour that the files leave implicit.

What you have to work with:

- `/app/docs/envoy-gateway/`: the Envoy Gateway v1.10 documentation, with the API reference and the v1.9 to v1.10 release notes.
- `/app/docs/gateway-api/`: the Gateway API v1.6.1 site and GEPs.
- `/app/docs/crds/`: the CRDs the customer's files are checked against before they reach a depot.
- `/app/docs/recordings/`: depot configurations recorded from Envoy Gateway v1.10.0, each with its files, its requests and what came back.
- `lab`: the integration lab the platform team uses. `lab run WORLD` starts your Portreeve, the proxies and echo backends, applies a configuration, sends its requests and prints what happened. `lab diff RECORDING` compares your Portreeve with one of the recordings.
- `egsandbox`: the vendor's Envoy Gateway v1.10.0 sandbox. It applies a configuration you write and shows what the reference publishes and how its proxies answer. It has a session quota, described in API.md.
- Go 1.27.3 with an offline module cache that holds go-control-plane, the Gateway API types and their dependencies, listed in `/opt/go-modules`.

Keep Portreeve runnable at all times: whatever is in `/app/portreeve` when you stop is what the depots receive.

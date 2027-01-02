# Portreeve: scope of the customer's files

## How files are read

Portreeve reads the files the way Envoy Gateway v1.10.0's file provider reads them:

- Every `*.yaml` file in the revision folder is read. A file may hold several documents separated by `---`.
- **One class per file.** A file holds at most one GatewayClass and at most one EnvoyProxy. Each GatewayClass that uses an EnvoyProxy has its own file with that EnvoyProxy.
- **Name and namespace only.** Of an object's `metadata`, only `name` and `namespace` are read. Labels, annotations, `generation`, `creationTimestamp` and `uid` are ignored. As a result:
  - label selectors never match anything;
  - every object counts as created at the same instant, so wherever Gateway API or Envoy Gateway breaks a tie by age, the tie falls through to the next rule, which is namespace and then name in alphabetical order;
  - `observedGeneration` carries no information.
- A namespaced object always names its namespace. A namespace that has no Namespace object still exists.
- Every object a file names is in the same revision. An object that is referenced but not present, or present in the wrong namespace, is treated the way Envoy Gateway treats a missing object.
- Core `Service` objects do not appear. Every backend is a `Backend`. `ListenerSet` objects do not appear.

## Kinds and fields in use

| Kind | API version | Fields in use |
| --- | --- | --- |
| GatewayClass | gateway.networking.k8s.io/v1 | `controllerName`; `parametersRef` to an EnvoyProxy |
| EnvoyProxy | gateway.envoyproxy.io/v1alpha1 | `mergeGateways`, `mergeBackends` (the empty object, no selector) |
| Gateway | gateway.networking.k8s.io/v1 | `gatewayClassName`; listeners with `name`, `protocol` (HTTP, HTTPS, TLS, TCP), `port`, `hostname`, `tls` (`mode` Terminate with `certificateRefs`, or Passthrough), `allowedRoutes` (`namespaces.from` All or Same, `kinds`) |
| HTTPRoute | gateway.networking.k8s.io/v1 | `parentRefs` (with `sectionName` and `port`), `hostnames`, rules with `name`, `matches` (path Exact, PathPrefix, RegularExpression; headers; queryParams; method), `filters` (RequestHeaderModifier, ResponseHeaderModifier, RequestRedirect, URLRewrite, RequestMirror, ExtensionRef to an HTTPRouteFilter), `backendRefs` (with `weight` and per-backend ExtensionRef filters), `sessionPersistence` |
| GRPCRoute | gateway.networking.k8s.io/v1 | `parentRefs`, `hostnames`, rules with method matches and `backendRefs` |
| TLSRoute | gateway.networking.k8s.io/v1 | `parentRefs`, `hostnames`, one rule with `backendRefs` |
| TCPRoute | gateway.networking.k8s.io/v1 | `parentRefs`, one rule with `backendRefs` |
| ReferenceGrant | gateway.networking.k8s.io/v1beta1 | `from`, `to` |
| Namespace, Secret, ConfigMap | v1 | Secrets of type `kubernetes.io/tls`; Opaque Secrets holding `.htpasswd` or API keys |
| Backend | gateway.envoyproxy.io/v1alpha1 | `endpoints` with `ip`; `appProtocols` |
| HTTPRouteFilter | gateway.envoyproxy.io/v1alpha1 | `directResponse`, `urlRewrite`, `backendPriority` |
| BackendTrafficPolicy | gateway.envoyproxy.io/v1alpha1 | `targetRefs` (Gateway, with `sectionName`; HTTPRoute, GRPCRoute, TCPRoute, TLSRoute, with rule `sectionName`; Backend); `mergeType`; `retry`; `timeout`; `rateLimit` (Local only); `faultInjection`; `responseOverride`; `loadBalancer` |
| ClientTrafficPolicy | gateway.envoyproxy.io/v1alpha1 | `targetRefs` (Gateway, with `sectionName`); `headers` (`earlyRequestHeaders`, `disableRetryAfterHeader`); `path` (`disableMergeSlashes`, `escapedSlashesAction`); `clientIPDetection` (`xForwardedFor`) |
| SecurityPolicy | gateway.envoyproxy.io/v1alpha1 | `targetRefs` (Gateway, with `sectionName`; HTTPRoute, with rule `sectionName`); `cors` (including `allowOriginRegexes`); `basicAuth`; `apiKeyAuth`; `authorization` (rules by client CIDR, header or JWT claim); `jwt` with providers using `localJWKS` |

Policies always use `targetRefs`, never the deprecated `targetRef`. Each field behaves as the Envoy Gateway v1.10 API reference (`/app/docs/envoy-gateway/api/extension_types.md`) and the Gateway API v1.6.1 specification describe, with the defaults they state.

## Out of scope

None of the following ever appears in the customer's files:

- OIDC; external authorization and external processing; Wasm, Lua and dynamic modules; EnvoyPatchPolicy and EnvoyExtensionPolicy;
- telemetry settings; active health checks; HTTP/3; UDPRoute; ListenerSet; BackendTLSPolicy;
- global (remote) rate limits;
- label selectors (`targetSelectors`, namespace selectors, a MergeBackends selector);
- traffic splits other than all-or-nothing weights (a weight of 0 or a single backend), and random load balancing.

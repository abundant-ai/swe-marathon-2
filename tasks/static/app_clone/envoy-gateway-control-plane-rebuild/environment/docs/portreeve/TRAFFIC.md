# Portreeve: traffic

The proxies must handle every request exactly as they handle it under Envoy Gateway v1.10.0. This page lists what the depot teams check about a request and the behaviour they rely on that the resource files leave implicit. Envoy Gateway's documentation, its v1.9 and v1.10 release notes, the recordings and the vendor sandbox are the authority on the rest.

## 1. What a request's outcome is

The platform's client and the echo backends (API.md, section 8) record each request's outcome. These parts must be the same as under Envoy Gateway:

- **How it ended.** The HTTP status code, or the gRPC status, or, for TCP and TLS passthrough, whether the exchange completed. Otherwise, how the connection ended (refused, reset, timed out, TLS handshake failed).
- **Who answered.** Which backend answered, if any. Backends sign their answers, so an answer built by a proxy never counts as a backend's.
- **What the backend received.** Method, path (as sent on the wire, including the query), host, and every request header except `x-request-id` and the lab's own `x-lab-rid`.
- **The response headers,** except `date`, `x-request-id` and `x-envoy-upstream-service-time`. A `retry-after` value is read only as "a whole number of seconds". In `set-cookie`, the `Expires` and `Max-Age` attributes are not read; the cookie's name, value and other attributes are.
- **The body** of any response that did not come from a backend: local replies, direct responses, response overrides, redirects.
- **The certificate.** For HTTPS and TLS, which certificate the client was shown.
- **How many times each backend received the request,** retries and mirrored copies included.

The client sends HTTP/1.1 requests exactly as written, including paths such as `//a`, `/a/%2Fb` or `/a/../b`, each on a new connection that closes after the answer. gRPC requests are unary calls over HTTP/2 with the route's host as `:authority`. A request with `repeat` is sent that many times back to back.

## 2. Behaviour the files leave implicit

- **Listener and connection defaults.** Path normalisation, merging of adjacent slashes, handling of escaped slashes, `x-forwarded-for` and `x-forwarded-proto`, the trusted-hops default, the `server` response header and the HTTP/1.1 and HTTP/2 options are those Envoy Gateway v1.10 applies, unless a ClientTrafficPolicy changes them.
- **Which rule wins.** Among the rules that match a request on the same listener and hostname, the order is the one Gateway API specifies and Envoy Gateway implements:
  - an exact path beats a prefix, a longer prefix beats a shorter one, and a regular expression comes after both;
  - then a method match;
  - then more header matches;
  - then more query parameter matches.

  Ties beyond that fall to the route that sorts first by namespace and then name, because creation times are equal (SCOPE.md).
  - A `PathPrefix` matches whole path segments: `/foo` matches `/foo` and `/foo/x` but not `/foobar`.
  - A `RegularExpression` path matches the whole path.
  - A more specific hostname beats a wildcard.
- **Requests that match nothing.** A request that reaches a listener but matches no route, or a route whose backend cannot be used, is answered by the proxy with Envoy Gateway's local reply for that case, status code and body included.
- **Redirects and rewrites.** These follow the Gateway API filter semantics and Envoy Gateway's extensions (HTTPRouteFilter `urlRewrite` and `directResponse`). That includes the `location` header and the status code of a redirect.
- **Mirrors.** A mirrored copy reaches its backend in addition to the original. Mirrored copies carry the host Envoy Gateway gives them.
- **Header modifiers.** Route filters and ClientTrafficPolicy `earlyRequestHeaders` change headers in the order Envoy Gateway applies them.
- **Local rate limits.** Since v1.10 a rate-limited 429 carries `Retry-After` unless `disableRetryAfterHeader` is set. A limit with a `Distinct` header selector keeps a separate budget for each value. The depots' limits are per hour.
- **Retries and timeouts.** These follow the BackendTrafficPolicy semantics: what triggers a retry, how many attempts, the per-request timeout and the status that results.
- **Session persistence.** Since v1.10 a session cookie always uses `Path=/`. When `sessionName` is omitted, Envoy Gateway generates the name, ending with a short hash of the route identity (see the v1.10.0 release notes).
- **Authentication and authorization.** Basic auth, API keys, JWT with a local JWKS, and authorization by client address, header or JWT claim give the status codes, bodies and forwarded headers Envoy Gateway's configuration gives. Every client connects from `127.0.0.1`.
- **TLS.** An HTTPS listener presents the certificate its `certificateRefs` select for the requested SNI. A TLS passthrough listener forwards the TLS connection, untouched, to the backend its TLSRoute selects by SNI.
- **Live changes.** API.md, section 6.

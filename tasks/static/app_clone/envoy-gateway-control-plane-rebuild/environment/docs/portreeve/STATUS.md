# Portreeve: statuses

The rule is simple to state: for every resource, Portreeve publishes the status that Envoy Gateway v1.10.0 publishes for the same files, read as SCOPE.md describes. This document says exactly which parts of a status the change-safety tooling reads, lists the condition types, reasons and messages, and records the behaviours the teams depend on most. Where anything here is less precise than Envoy Gateway's behaviour, Envoy Gateway's behaviour is the requirement. The recordings and the vendor sandbox show it.

## 1. What is read

A published status is read as a set of **entries**:

| Entry | Comes from | Read |
| --- | --- | --- |
| A resource's own conditions | `status.conditions` of a GatewayClass, a Gateway, a Backend | the conditions |
| A listener | one item of a Gateway's `status.listeners`, by `name` | the conditions, `supportedKinds` (as a set of group and kind), `attachedRoutes` |
| A route parent | one item of an HTTPRoute's, GRPCRoute's, TLSRoute's or TCPRoute's `status.parents`, by its `parentRef` | the conditions, `controllerName` |
| A policy ancestor | one item of a BackendTrafficPolicy's, ClientTrafficPolicy's or SecurityPolicy's `status.ancestors`, by its `ancestorRef` | the conditions, `controllerName` |

- A `parentRef` or `ancestorRef` is identified by group, kind, namespace, name, sectionName and (for parents) port, with Gateway API's defaults filled in for omitted fields: group `gateway.networking.k8s.io`, kind `Gateway`, the resource's own namespace.
- **Conditions** are compared as a set of (`type`, `status`, `reason`). A `message` is compared word for word only where Envoy Gateway's message is one of the messages in section 4. `lastTransitionTime` and `observedGeneration` are not read.
- An entry matches when everything read in it is the same.
- A resource for which Envoy Gateway publishes no status must have no entries. That means no `status`, an empty one, or no entry in `/v1/statuses` at all.
- An entry that Envoy Gateway does not publish counts against the resource it belongs to. Examples are an extra listener, an extra parent or an extra ancestor.
- Gateway `addresses`, GatewayClass `supportedFeatures` and any other status fields are not read.

## 2. Which resources get a status

- **GatewayClass.** Only classes whose `controllerName` is `gateway.envoyproxy.io/gatewayclass-controller` get a status. A class with another controller gets none, and neither do its Gateways.
- **Gateway.** Every Gateway of a managed class gets one, with one listener entry for each listener in its spec.
- **Routes.** A route gets one parent entry for each `parentRef` that names a Gateway of a managed class. A `parentRef` naming anything else (another controller's Gateway, a missing Gateway) produces no entry. A route with no such `parentRef` gets no status. The depots' Envoy Gateway v1.10.0 carries one local fix here: the released program's standalone status writer drops every route's parent entries. The statuses in this document, in the recordings and in the sandbox are those of the fixed program.
- **Policies.** A policy gets ancestor entries for the Gateways its targets lead to: the targeted Gateway, the Gateway of a targeted listener (with its `sectionName`), or the parent Gateways of a targeted route. A policy whose target does not exist, or is in another namespace, gets no status.
- **Backend.** Every Backend gets a status.
- **Other kinds** (EnvoyProxy, HTTPRouteFilter, ReferenceGrant, Secret, ConfigMap, Namespace) are not read, whatever is published for them.

## 3. Condition types and reasons

Statuses use only these condition types:

`Accepted`, `ResolvedRefs`, `Programmed`, `Conflicted`, `OverlappingTLSConfig`, `PartiallyInvalid`, `RouteRulesOverlap`, `BackendPriorityIneffective`, `BackendsAvailable`, `Overridden`, `Merged`, `Warning`.

They use only these reasons:

| Where | Reasons |
| --- | --- |
| GatewayClass, Gateway | `Accepted`, `InvalidParameters`, `Pending`, `Unsupported`, `ListenersNotValid`, `Invalid`, `Programmed`, `NoResources`, `AddressNotAssigned`, `AddressNotUsable`, `UnsupportedAddress` |
| Listeners | `Accepted`, `PortUnavailable`, `UnsupportedProtocol`, `HostnameConflict`, `ProtocolConflict`, `NoConflicts`, `ResolvedRefs`, `InvalidCertificateRef`, `InvalidRouteKinds`, `RefNotPermitted`, `PartiallyInvalidCertificateRef`, `SDSCertificateOpaque`, `OverlappingHostnames`, `OverlappingCertificates`, `Programmed`, `Invalid`, `Pending` |
| Route parents | `Accepted`, `NotAllowedByListeners`, `NoMatchingListenerHostname`, `NoMatchingParent`, `UnsupportedValue`, `IncompatibleFilters`, `Pending`, `ResolvedRefs`, `RefNotPermitted`, `InvalidKind`, `BackendNotFound`, `InvalidBackendRef`, `InvalidBackendFilters`, `InvalidBackendTLS`, `UnsupportedProtocol`, `PortNotFound`, `PortNotSpecified`, `UnsupportedAddressType`, `InvalidAddress`, `EndpointsNotFound`, `UnsupportedRefValue`, `RouteRulesOverlap`, `BackendPriorityIneffective`, `BackendsAvailable` |
| Policy ancestors | `Accepted`, `Conflicted`, `Invalid`, `TargetNotFound`, `Overridden`, `Merged`, `NotMerged`, `Warnings`, `BehaviorChange`, `UnsupportedField`, `DeprecatedField` |

An entry whose conditions would fall outside these tables does not occur in the customer's depots.

## 4. Messages compared word for word

Wherever Envoy Gateway's message is one of the following, Portreeve's message must be identical. Each line is a pattern in regular-expression syntax, matched against the whole message. Where a pattern contains `.+` or `\S+`, the text there is whatever Envoy Gateway puts there, for example the names and order of the routes listed.

```
Valid GatewayClass
Listener has been successfully translated
Listener references have been resolved
Sending translated listener configuration to the data plane
Listener must have TLS set when protocol is HTTPS\.
Route is accepted
Resolved all the Object references for the Route
No listeners included by this parent ref allowed this attachment\.
There were no hostname intersections between the (HTTPRoute|GRPCRoute|TLSRoute) and this parent ref's Listener\(s\)\.
Overlapping match conditions with route\(s\): .+
Backend priority has no effect on rule \d+ because its backends are split into separate clusters: .+
Failed to process route rule \d+ backendRef \d+: .+
The Backend was accepted
Policy has been accepted\.
Unable to target (section of \S+|\S+ \S+), another (BackendTrafficPolicy|ClientTrafficPolicy|SecurityPolicy) has already attached to it
This policy is being overridden by other (backendTrafficPolicies|securityPolicies) for these routes: \[.*\]
There are existing ClientTrafficPolicies that are overriding these sections \[.*\]
No section name \S+ found for Gateway \S+
```

Messages not on this list are not compared, but an informative message is still expected.

## 5. Behaviours the teams depend on

These are among the decisions the conditions above record. Each follows Envoy Gateway v1.10 and its documentation.

- **Attachment.**
  - A route parent is accepted only if at least one listener it selects allows the route's kind and namespace, and the route's hostnames intersect that listener's hostname.
  - `sectionName` and `port` narrow the listeners a `parentRef` selects. A `sectionName` that names no listener, or a `sectionName` whose listener has a different `port`, selects nothing.
  - A listener's `attachedRoutes` counts the routes accepted on it.
  - Cross-namespace backend and certificate references need a ReferenceGrant in the target's namespace that matches the referring kind, the referring namespace, and the target's group, kind and (when given) name.
- **Listeners.**
  - Listeners on one Gateway that share a port must agree on protocol and must not repeat a hostname.
  - Within a merged class, the same rule spans all of the class's Gateways.
  - An HTTPS listener needs a usable certificate. Some invalid certificate references give `PartiallyInvalidCertificateRef`.
  - TCP listeners cannot share a port.
- **Overlapping rules (v1.9 and later).** When rules of routes attached to the same listener and hostname have identical match conditions, every route involved carries `RouteRulesOverlap` (status `True`) on that parent. The message lists the other routes involved.
- **Backend priority (v1.10).** A rule that gives its backends priorities through HTTPRouteFilter `backendPriority`, where those backends end up in separate clusters, carries `BackendPriorityIneffective` (status `True`).
- **Policy precedence.** The more specific attachment wins: a route rule over a route, a route over a Gateway listener, and a Gateway listener over a Gateway. A less specific policy that is displaced for some routes or sections carries `Overridden`.
- **Two policies of one kind on one target.** Two policies of the same kind that target the same resource at the same level conflict. Creation times are equal (SCOPE.md), so the one whose namespace and name sort first is accepted, and the other is `Accepted` `False` with reason `Conflicted`.
- **Merging.** A route-level policy with `mergeType` merges into the closest Gateway-level or listener-level policy of its kind. A merged result is reported with the `Merged` condition.
- **Merged backends (v1.10).**
  - With `mergeBackends` set on a class's EnvoyProxy, routes that reference the same Backend share one cluster where that is safe.
  - A BackendTrafficPolicy that targets a Backend applies only where that Backend resolves into a merged cluster. A Backend that never merges for its Gateways is reported with reason `NotMerged`.
- **JWT authorization (v1.10).** An authorization rule that names a JWT provider the policy does not define makes the policy `Accepted` `False`. Requests to the targeted routes are then answered as Envoy Gateway answers them.

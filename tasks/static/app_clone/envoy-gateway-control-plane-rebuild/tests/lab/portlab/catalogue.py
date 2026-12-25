"""The condition types and reasons Portreeve publishes, and the messages that must match word for word.

This module is the machine-readable copy of the tables in /app/docs/portreeve/STATUS.md.
"""

import re

CONDITION_TYPES = (
    "Accepted",
    "ResolvedRefs",
    "Programmed",
    "Conflicted",
    "OverlappingTLSConfig",
    "PartiallyInvalid",
    "RouteRulesOverlap",
    "BackendPriorityIneffective",
    "BackendsAvailable",
    "Overridden",
    "Merged",
    "Warning",
)

REASONS = (
    # GatewayClass and Gateway
    "Accepted",
    "InvalidParameters",
    "Pending",
    "Unsupported",
    "ListenersNotValid",
    "Invalid",
    "Programmed",
    "NoResources",
    "AddressNotAssigned",
    "AddressNotUsable",
    "UnsupportedAddress",
    # listeners
    "PortUnavailable",
    "UnsupportedProtocol",
    "HostnameConflict",
    "ProtocolConflict",
    "NoConflicts",
    "ResolvedRefs",
    "InvalidCertificateRef",
    "InvalidRouteKinds",
    "RefNotPermitted",
    "PartiallyInvalidCertificateRef",
    "SDSCertificateOpaque",
    "OverlappingHostnames",
    "OverlappingCertificates",
    # routes
    "NotAllowedByListeners",
    "NoMatchingListenerHostname",
    "NoMatchingParent",
    "UnsupportedValue",
    "IncompatibleFilters",
    "InvalidKind",
    "BackendNotFound",
    "InvalidBackendRef",
    "InvalidBackendFilters",
    "InvalidBackendTLS",
    "PortNotFound",
    "PortNotSpecified",
    "UnsupportedAddressType",
    "InvalidAddress",
    "EndpointsNotFound",
    "UnsupportedRefValue",
    "RouteRulesOverlap",
    "BackendPriorityIneffective",
    "BackendsAvailable",
    # policies
    "Conflicted",
    "TargetNotFound",
    "Overridden",
    "Merged",
    "NotMerged",
    "Warnings",
    "BehaviorChange",
    "UnsupportedField",
    "DeprecatedField",
)

MESSAGE_TEMPLATES = (
    r"Valid GatewayClass",
    r"Listener has been successfully translated",
    r"Listener references have been resolved",
    r"Sending translated listener configuration to the data plane",
    r"Listener must have TLS set when protocol is HTTPS\.",
    r"Route is accepted",
    r"Resolved all the Object references for the Route",
    r"No listeners included by this parent ref allowed this attachment\.",
    (
        r"There were no hostname intersections between the (HTTPRoute|GRPCRoute|TLSRoute) and this "
        r"parent ref's Listener\(s\)\."
    ),
    r"Overlapping match conditions with route\(s\): .+",
    (
        r"Backend priority has no effect on rule \d+ because its backends are split into separate "
        r"clusters: .+"
    ),
    r"Failed to process route rule \d+ backendRef \d+: .+",
    r"The Backend was accepted",
    r"Policy has been accepted\.",
    (
        r"Unable to target (section of \S+|\S+ \S+), another (BackendTrafficPolicy|ClientTrafficPolicy"
        r"|SecurityPolicy) has already attached to it"
    ),
    (
        r"This policy is being overridden by other (backendTrafficPolicies|securityPolicies) for "
        r"these routes: \[.*\]"
    ),
    r"There are existing ClientTrafficPolicies that are overriding these sections \[.*\]",
    r"No section name \S+ found for Gateway \S+",
)

_COMPILED = [re.compile(f"^(?:{t})$", re.DOTALL) for t in MESSAGE_TEMPLATES]


def message_is_compared(message):
    return any(c.match(message) for c in _COMPILED)


def entry_in_tables(entry):
    """True when every condition's type and reason is in the tables."""
    for t, _, r in entry["conditions"]:
        if t not in CONDITION_TYPES or r not in REASONS:
            return False
    return True


def entries_match(gold, got):
    """Does a published entry match the reference entry? Conditions are compared as sets of
    (type, status, reason); a message is compared only where the reference message is one of the
    templates above; listeners also compare supportedKinds and attachedRoutes; parents and
    ancestors also compare controllerName."""
    if got is None:
        return False
    if gold["conditions"] != got.get("conditions"):
        return False
    for t, msg in gold.get("messages", {}).items():
        if message_is_compared(msg) and got.get("messages", {}).get(t) != msg:
            return False
    for k in ("kinds", "attached", "controller"):
        if k in gold and gold[k] != got.get(k):
            return False
    return True

# Trust configuration and time

## The trust file

`--trust` names a JSON file holding this deployment's trust lists (13.4):

```json
{
  "signers":  [ { "pem": "-----BEGIN CERTIFICATE-----\n...", "notBefore": "2025-01-01T00:00:00Z" } ],
  "extraEku": [ { "oid": "1.3.6.1.5.5.7.3.36", "anchors": [ { "pem": "..." } ] } ],
  "tsa":      [ { "pem": "...", "notAfter": "2031-01-01T00:00:00Z" } ],
  "private":  [ "-----BEGIN CERTIFICATE-----\n..." ]
}
```

- `signers`: the trust anchor configurations for the `c2pa-kp-claimSigning` EKU (1.3.6.1.4.1.62558.2.1), that is, the
  C2PA Trust List of this deployment.
- `extraEku`: further accepted EKUs, each with its own list of trust anchor configurations (13.4.1). A signer's
  certificate may use only the anchors listed for EKUs present in that certificate (13.5.1.2).
- `tsa`: the trust anchor configurations for time stamping authorities (13.4.2). They are never used for claim
  signers, and the signer lists are never used for time stamps.
- `private`: the private credential store (13.4.3): end-entity certificates trusted directly as claim signers. They
  are not trust anchors, cannot issue certificates and do not apply to time stamps.

A trust anchor configuration is a certificate with optional `notBefore` and `notAfter` limits (RFC 3339). Any of the
four members may be absent or empty.

## Time

`--now` is the current time of the validation (RFC 3339). Use it wherever Chapter 14 says "current time"; never read the
machine clock for validation decisions. The report's `validationTime` is free.

## Revocation

This deployment never performs online lookups. Revocation information comes only from what the manifest carries; when
14.9 would fall back to an online OCSP query, the validator chooses not to perform it (see ERRATA E9).

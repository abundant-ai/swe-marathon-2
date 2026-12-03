# The report

`c2pav` prints one JSON object with three members:

```json
{
  "crjson": { "@context": {...}, "jsonGenerator": {...}, "manifests": [ ... ] },
  "states": { "urn:c2pa:...": "Trusted", ... },
  "asset": { "activeManifest": "urn:c2pa:...", "verdict": "Valid" }
}
```

The files in `/app/examples/*/expected.json` are complete, correct reports.

## 1. `crjson`

A crJSON 2.5 document (`/app/spec/crjson-format.html`):

- `@context` and `jsonGenerator` are free (any valid values).
- `manifests` lists every manifest in the store, active manifest first (the reverse of store order). It is empty when
  the asset has no usable manifest store.
- Each manifest object has `label`, `isUpdateManifest`, `isCompressedManifest` (always `false` here), `assertions`,
  `claim.v2`, `signature` and `validationResults`, and `ingredientDeltas` when it has any (section 3).

`validationResults` holds the arrays `success`, `informational` and `failure` directly (no `statusCodes` wrapper),
plus `specVersion` (`"2.5.0"`) and `validationTime` (free). A manifest that was not validated (section 4) has three
empty arrays.

The other members of a manifest object:

- `assertions`: one member per assertion box in the manifest's assertion store, keyed by the box label as stored
  (instance suffixes such as `__1` included). CBOR assertions are mapped with the crJSON CBOR table: byte strings
  become `"b64'<standard base64>'"`, tag 0 date strings become plain strings, integers stay integers. JSON assertions
  appear as parsed. Anything else (embedded files, redacted assertions, content that does not decode) is `{}`.
- `claim.v2`: the claim map mapped the same way, with `gathered_assertions` and `redacted_assertions` set to `[]` when
  absent. `{}` when the claim cannot be decoded.
- `signature`: `{}` when the claim signature has no usable credential. Otherwise `algorithm` (the name from the
  table in ERRATA E3, or `"Unknown"`), `certificateInfo` for the signer's certificate (the first certificate of the
  chain), and `timeStampInfo` when a time stamp passed validation (`timeStamp.trusted` and `timeStamp.validated`):
  `timestamp` (the TSA's `genTime`) and `certificateInfo` of the TSA's certificate.
- `certificateInfo`: `serialNumber` (decimal string), `issuer` and `subject` (maps from attribute short names `C`,
  `ST`, `L`, `O`, `OU`, `CN` to values; any other attribute keyed by its dotted OID), and `validity` with `notBefore`
  and `notAfter`.
- All times are RFC 3339 UTC with seconds and a `Z`, for example `2026-05-04T10:20:30Z`.

## 2. Status entries

A status entry is the combination (manifest label, category, code, url), where the category is `success`,
`informational` or `failure` and the manifest is the one whose `validationResults` holds it.

- Entries form a set: an identical entry reported twice counts once, and order does not matter.
- `explanation` is optional and ignored.
- Codes outside Appendix D (for example `com.example.*`) are ignored.
- Every `url` is an absolute JUMBF URI, `self#jumbf=/c2pa/<manifest label>/...`, built from the box labels as stored.
  A relative reference such as `self#jumbf=c2pa.assertions/c2pa.actions.v2` is resolved against the manifest that
  contains it before it is reported. Which box each code points at is fixed by ERRATA E1.
- Which manifest holds an entry is fixed by ERRATA E2.

## 3. Ingredient deltas

When an ingredient assertion in manifest M has a `validationResults.activeManifest` map and its `activeManifest`
reference resolves to a manifest X in the store, compare, category by category, the (code, url) pairs stored there
with the (code, url) pairs this validation produced for X. A pair present on exactly one side is a delta. If there is
at least one delta, M's `ingredientDeltas` gets an entry:

```json
{ "ingredientAssertionURI": "self#jumbf=/c2pa/<M>/c2pa.assertions/<ingredient label>",
  "validationDeltas": { "success": [...], "informational": [...], "failure": [...] } }
```

Each delta entry is reported in its category with its code and url. Delta entries are compared like status entries,
keyed by the ingredient assertion URI.

## 4. Which manifests are validated

The active manifest (the last manifest in the store) is validated, and so is every ingredient manifest reached through
the recursion of 14.11.3.3, including the rule that skips an ingredient assertion that does not resolve, whose hash
does not match, or whose content is only zeros. Every other manifest in the store is listed in `crjson.manifests` but
is not validated, has empty results and has no entry in `states`.

## 5. States

`states` maps the label of every validated manifest to one of `Trusted`, `Valid`, `WellFormed` or `Rejected`, from
the failure and success entries in that manifest's `validationResults` (deltas do not count):

- `Rejected`: it has a failure entry whose code is not one of `claimSignature.mismatch`,
  `claimSignature.outsideValidity`, `signingCredential.invalid`, `signingCredential.untrusted` and
  `signingCredential.ocsp.revoked`.
- otherwise `WellFormed`: it lacks the success entry `claimSignature.validated` or `claimSignature.insideValidity`,
  or it has a failure entry `claimSignature.mismatch`, `claimSignature.outsideValidity`,
  `signingCredential.invalid` or `signingCredential.ocsp.revoked`.
- otherwise `Trusted`: it has the success entry `signingCredential.trusted`.
- otherwise `Valid`.

## 6. The asset

- `activeManifest`: the label of the active manifest, or `null` when there is no usable manifest store.
- `verdict`:
  - `NoCredentials` when no manifest store is located, or more than one is (14.5);
  - `Trusted` or `Valid` when the active manifest has that state and has the success entry
    `assertion.dataHash.match`;
  - `Invalid` otherwise.

## 7. Shape check

`python3 /app/examples/check_report.py REPORT.json` checks the members and types above. It says nothing about whether
the entries are right.

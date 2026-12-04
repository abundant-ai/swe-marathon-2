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
- `manifests` lists every manifest superbox in the store once, active manifest first (the reverse of store order),
  whether it was validated or not, and nothing else. It is empty when the asset has no usable manifest store (ERRATA
  E15 says when a store is usable).
- Each manifest object has exactly the members `label`, `isUpdateManifest`, `isCompressedManifest` (always `false`
  here), `assertions`, `claim.v2`, `signature` and `validationResults`, plus `ingredientDeltas` when it has any
  (section 3). A manifest object with any other member is not the expected object.

`validationResults` holds the arrays `success`, `informational` and `failure` directly (no `statusCodes` wrapper),
plus `specVersion` (`"2.5.0"`) and `validationTime` (free). A manifest that was not validated (section 4) has three
empty arrays.

The other members of a manifest object:

- `assertions`: one member per assertion box in the manifest's assertion store, keyed by the box label as stored
  (instance suffixes such as `__1` included). The value is:
  - for a CBOR assertion whose content is a map, the map converted with the CBOR mapping below; for one whose content
    decodes to anything other than a map, `{"value": <the converted value>}`;
  - for a JSON assertion, the parsed content when it is an object or an array, otherwise `{}`;
  - `{}` for everything else: embedded files, redacted assertions, and content that does not decode.
- The CBOR mapping: text strings, integers, floating-point numbers, `true`, `false` and `null` map to their JSON
  counterparts (a floating-point value with no fractional part compares equal to the integer); byte strings become
  `"b64'<standard base64>'"`; a tag 0 date string becomes the plain string; any other tag is dropped and its content
  converted; arrays and maps are converted member by member; a map key that is not a text string becomes the
  compact JSON text of the converted key: no spaces, object members in sorted order, characters outside ASCII written
  as themselves (for example `"1"`, `"-7"`, `"[1,2]"`, `"\"b64'AQI='\""`); when two keys of one map convert to the same
  text, the later one is kept; other simple values, NaN and the infinities become `null`.
- `claim.v2`: the claim map mapped the same way, with `gathered_assertions` and `redacted_assertions` set to `[]` when
  absent. `{}` when the manifest has no claim, more than one, or one that does not decode to a map (`claim.missing`,
  `claim.multiple`, `claim.cbor.invalid`), and for a manifest whose label is shared with another manifest (ERRATA
  E15). This holds for every manifest listed, validated or not.
- `signature`: `{}` when the manifest was not validated (section 4), when its `claim.v2` is `{}`, when its claim
  signature box is missing or holds no decodable `COSE_Sign1_Tagged` structure (ERRATA E16), and when there is no
  usable credential (ERRATA E4). Otherwise `algorithm` (the name from the table in ERRATA E3, or `"Unknown"`),
  `certificateInfo` for the signer's certificate (the first certificate of the chain), and `timeStampInfo` when a
  time stamp passed validation (`timeStamp.trusted` and `timeStamp.validated`): `timestamp` (the TSA's `genTime`) and
  `certificateInfo` of the TSA's certificate.
- `certificateInfo`: `serialNumber` (decimal string), `issuer` and `subject` (maps from attribute short names `C`,
  `ST`, `L`, `O`, `OU`, `CN` to values; any other attribute, `emailAddress` included, keyed by its dotted OID such as
  `1.2.840.113549.1.9.1`; when an attribute occurs more than once, the last occurrence in the name's order is kept),
  and `validity` with `notBefore` and `notAfter`.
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
with the (code, url) pairs this validation produced for X. A pair present on exactly one side is a delta: this is the
validator's procedure of 14.11.3.3 (stored entries not returned by the validation, and returned entries not stored),
which this deployment follows where the description of the `validationDeltas` field in the ingredient assertion
(16.5) reads differently. If there is at least one delta, M's `ingredientDeltas` gets an entry:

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

- `activeManifest`: the label of the active manifest, or `null` when there is no usable manifest store or the active
  manifest's label is shared with another manifest (ERRATA E15).
- `verdict`:
  - `NoCredentials` when no usable manifest store is located, or more than one store is (14.5, ERRATA E15);
  - `Trusted` or `Valid` when the active manifest has that state and has the success entry
    `assertion.dataHash.match`;
  - `Invalid` otherwise.

## 7. Shape check

`python3 /app/examples/check_report.py REPORT.json` checks the members and types above. It says nothing about whether
the entries are right.

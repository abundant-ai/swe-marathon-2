# Deployment readings of C2PA 2.5

Where the 2.5 text is ambiguous, leaves a choice to the validator, or contradicts itself, this deployment reads it as
below. Section numbers refer to `/app/spec/C2PA_Specification.html`.

## E1. Which box a code's `url` names (Appendix D, "url Usage")

| Codes | `url` |
|---|---|
| claim-level codes: `claim.*`, `manifest.*`, `assertion.missing`, `assertion.outsideManifest`, `assertion.selfRedacted` | the claim box, `.../<manifest>/c2pa.claim.v2` |
| `claimSignature.*`, `signingCredential.*`, `timeStamp.*`, `timeOfSigning.*` | the claim signature box the claim names, `.../<manifest>/c2pa.signature`. For `claimSignature.missing` it is the absolute form of the claim's `signature` reference, or `.../<manifest>/c2pa.signature` when the claim has none |
| `assertion.multipleHardBindings` | the assertion store box, `.../<manifest>/c2pa.assertions` |
| `assertion.hashedURI.*`, `assertion.cbor.invalid`, `assertion.json.invalid`, `assertion.undeclared`, `assertion.metadata.malformed`, `assertion.action.redacted` | the assertion |
| `assertion.action.*` other than `redacted` | the actions assertion that holds the action. The rule of 14.10.1.2 about `c2pa.created`/`c2pa.opened` names the first actions assertion of `created_assertions`, or of `gathered_assertions` when `created_assertions` has none |
| `hashedURI.missing`, `hashedURI.mismatch` | the assertion that holds the reference |
| `assertion.ingredient.malformed`, `ingredient.*` | the ingredient assertion |
| `assertion.redacted` | the redacted assertion that is still referenced |
| `assertion.notRedacted` | the assertion that should have been redacted |
| `assertion.dataHash.*` | the hard-binding assertion, in whichever manifest it lives |
| `algorithm.unsupported` | the claim box when it is the claim signature's algorithm; otherwise the box whose hash could not be computed: the referenced assertion for a reference in the claim, the assertion holding the reference for a reference inside an assertion, the ingredient assertion for its `activeManifest` or `claimSignature` check in 14.11.3.3, and the hard-binding assertion for the content check |

## E2. Which manifest's results hold a code

A code goes into the `validationResults` of the manifest being validated when the check runs, with two exceptions:

- the codes of 14.11.3.3.1 and 14.11.3.3.2 (`ingredient.*`, and `algorithm.unsupported` raised there) go to the
  manifest that holds the ingredient assertion;
- the content check of 14.12 (`assertion.dataHash.*` and the `claim.hardBindings.missing` it can raise) goes to the
  active manifest, even when the hard binding is found in a standard manifest reached through update manifests.

`assertion.ingredient.malformed` belongs to the ingredient assertion's own checks, so it goes to the manifest that
holds that assertion, like the `ingredient.*` codes.

## E3. Signature algorithms (12.3.1)

COSE algorithm identifiers accepted, with the name used in `signature.algorithm`:

| id | name | | id | name |
|---|---|---|---|---|
| -7 | ES256 | | -37 | PS256 |
| -35 | ES384 | | -38 | PS384 |
| -36 | ES512 | | -39 | PS512 |
| -9 | ESP256 | | -8 | Ed25519 (the EdDSA entry; Ed25519 keys only) |
| -51 | ESP384 | | -48 | ML-DSA-44 |
| -52 | ESP512 | | -49 | ML-DSA-65 |
| | | | -50 | ML-DSA-87 |

Any other value of the protected `alg` header (label 1), or no `alg` there, is `algorithm.unsupported`, and the
signature is then not verified (no `claimSignature.validated` or `claimSignature.mismatch`).

A key that is not correct for the algorithm makes the signature fail: `claimSignature.mismatch`. ECDSA needs a P-256,
P-384 or P-521 key (any of the three is accepted with ES256, ES384 and ES512; ESP256, ESP384 and ESP512 need P-256,
P-384 and P-521 respectively), RSASSA-PSS needs an RSA key of at least 2048 bits (salt length equal to the hash
length), EdDSA needs an Ed25519 key, and each ML-DSA identifier needs a key of its own parameter set (pure ML-DSA,
empty context). ECDSA signatures are the fixed-length `r || s` form of RFC 9053.

## E4. The credential (13.2, 13.5)

- The credential is the `x5chain` header, under the integer label 33 or the text label `x5chain`, in either bucket.
  When both labels are present, label 33 is used. The same label in both buckets, or no `x5chain` at all, or a
  certificate that does not parse, means there is no usable credential.
- With no usable credential, the only result for the credential, trust, signature, validity, revocation and `iat`
  checks is the failure `signingCredential.invalid`. Time-stamp codes and `algorithm.unsupported` are still reported.
- The signer's certificate fails the profile of 13.5.1.1, giving `signingCredential.invalid`, when any of these holds:
  its signature algorithm is not in the list of 13.5.1.1 (or is RSASSA-PSS with bad parameters); its key is an EC key
  not on P-256/P-384/P-521, an RSA key under 2048 bits, or a key type that is neither EC, RSA, Ed25519 nor ML-DSA. For a
  certificate that is not in the private credential store, also: it is not version 3; it asserts `cA`; its Key Usage
  is absent, lacks `digitalSignature` or asserts `keyCertSign`; it is not self-signed and has no Authority Key
  Identifier; its Extended Key Usage is absent or empty, contains `anyExtendedKeyUsage`, or contains
  `id-kp-timeStamping` or `id-kp-OCSPSigning`. The profile check does not stop the other checks.

## E5. Trust chains (14.7, 13.5.1.2)

- A certificate in the private credential store (exact DER match) is `signingCredential.trusted`, whatever its chain.
- Otherwise the usable anchors are those listed for the EKUs present in the signer's certificate, minus anchor
  configurations whose `notBefore`/`notAfter` exclude the check time: the attested time of a time stamp that passed
  validation, or `--now` when there is none.
- A chain is built from the signer's certificate through the other `x5chain` certificates to one of those anchors.
  Each link must verify with the issuer's key and match names; every `x5chain` certificate used as an issuer must
  assert `cA` and, if it has Key Usage, `keyCertSign` (anchors are trusted as configured). Validity periods play no part in building the chain (they are checked
  separately, E6). Success is `signingCredential.trusted`, otherwise `signingCredential.untrusted`.

## E6. Validity (14.8)

`claimSignature.insideValidity` or `claimSignature.outsideValidity` compares the check time of E5 with the validity
periods (bounds included) of: the certificates of the chain that was built plus its anchor, when the signer is trusted
through an anchor; the signer's certificate alone, when it is trusted through the private credential store; all
`x5chain` certificates, when it is untrusted.

## E7. Time stamps (14.8.1, 14.8.2)

- The time stamp is read from the `sigTst2` header when one is present, otherwise from `sigTst`. Each header is taken
  from the unprotected bucket, or from the protected bucket when the unprotected bucket does not have it.
- A `sigTst2` token's message imprint covers ToBeSigned of `["CounterSignature", <protected header bstr>, h'',
  <the claim signature encoded as a CBOR bstr>]`; a `sigTst` (v1) token's covers `["CounterSignature",
  <protected header bstr>, h'', <claim bytes>]`.
- The steps of 14.8.2 run in order and the first failing step decides the single informational code; nothing after
  it is reported for that time stamp. A token that cannot be parsed as an RFC 3161 TimeStampToken, a `tstTokens` array
  that does not hold exactly one token, or (v1) a response status other than 0 or 1 is `timeStamp.malformed`.
- Step 1 maps the CMS signature algorithm onto the 12.3 list: ecdsa-with-SHA256/384/512, id-RSASSA-PSS with SHA-256,
  SHA-384 or SHA-512 (MGF1 with the same hash), id-Ed25519 and id-ml-dsa-44/65/87 are allowed. Anything else,
  including sha256WithRSAEncryption, is `timeStamp.untrusted`.
- The TSA chain is built from the TSA's certificate through the token's other certificates to the `tsa` anchors,
  using anchor limits against `genTime`. The TSA's certificate must not assert `cA`, must not have `keyCertSign`, and
  must have an Extended Key Usage of exactly `id-kp-timeStamping`; when it does not, the step reports both
  `timeStamp.untrusted` and `timeStamp.credentialInvalid`.
- `timeStamp.outsideValidity` checks `genTime` against the TSA's certificate, the chain certificates and the anchor.

## E8. Claimed time of signing (14.8.3)

This deployment validates `iat` whenever it is present: the protected header with the text label `iat`, an integer
NumericDate. It reports `timeOfSigning.insideValidity` when that time is inside the validity periods of the E6
certificates and not later than the `genTime` of a time stamp that passed validation, and
`timeOfSigning.outsideValidity` otherwise.

## E9. Revocation (14.9)

- Revocation is checked only when the signer's certificate has an Authority Information Access extension with an OCSP
  location. Without one, no revocation code is reported.
- The stapled responses are the `ocspVals` of the `rVals` header, taken from the unprotected bucket when it is a map
  there, otherwise from the protected bucket. They are tried in order, and the first
  SingleResponse that meets every condition of 14.9.1 with a status of `good` or `revoked` decides: `good` gives
  `signingCredential.ocsp.notRevoked`, `revoked` gives `signingCredential.ocsp.revoked`. A response with status
  `unknown` decides nothing. RFC 6960 acceptance means: a successful response, a SingleResponse whose
  CertID (SHA-1, SHA-256, SHA-384 or SHA-512) matches the signer's certificate and the issuer's name and key, a valid
  signature, and an authorized responder (the issuing CA itself, or a certificate the issuing CA signed directly
  that has the `id-kp-OCSPSigning` EKU, identified by name or key hash). Interval bounds are included.
- When no stapled response decides, the online query of 14.9.2 is not performed: `signingCredential.ocsp.skipped`.
- Certificate status assertions in other manifests are not used here.

## E10. Assertions (14.10.4)

- A reference in `created_assertions`/`gathered_assertions` whose `hash` field is absent is
  `assertion.hashedURI.mismatch`. An assertion whose hash algorithm cannot be determined or is not allowed is
  `algorithm.unsupported` and gets no `assertion.hashedURI.*` code.
- `assertion.cbor.invalid` and `assertion.json.invalid` are reported for every resolved assertion whose URI is not in
  the list of redacted assertions and whose content does not decode, whether or not its hash matched. This holds for
  CBOR and JSON alike, and also when the content looks redacted (only zero bytes, or the redaction UUID) but the
  assertion is not in the list: such content does not decode.
- CBOR content decodes when the assertion has exactly one `cbor` content box and it holds one well-formed RFC 8949
  data item with nothing after it, text strings in valid UTF-8, and these limits: at most 500 levels of nesting (the
  item itself is level 1; each array, map or tag adds a level); no map key that is a map, or an array holding an array
  or a map. When a map repeats a key, the later value is kept.
- JSON content decodes when the assertion has exactly one `json` content box and it holds UTF-8 text with no byte
  order mark that is one RFC 8259 JSON value, at most 500 levels deep (counted as for CBOR). `NaN`, `Infinity` and
  `-Infinity` are not JSON. When an object repeats a member name, the later value is kept.
- An assertion whose URI is in the list of redacted assertions gets no hash code; if it is an actions assertion it is
  `assertion.action.redacted`.
- "Redacted content" (14.10.3, 14.11.3.3) means: every content box either is a `uuid` box whose 16-byte ID is the C2PA
  Redaction UUID followed only by zero bytes, or holds only zero bytes. Anything else in a redacted assertion is
  `assertion.notRedacted`.
- The structural rules of 14.10.1.2 count the references in both `created_assertions` and `gathered_assertions`.
  The content check of 14.12 uses only a hard binding listed in `created_assertions`; when there is more than one
  there, the content is not checked.

## E11. References inside assertions (14.10.4.3)

- The hashed URIs checked are: in actions, each `parameters.ingredients` entry and each `parameters.relatedAssertions`
  entry; in ingredient assertions, `thumbnail`, `data` (when it is a `self#jumbf` URI), `claimSignature` and each
  `relatedAssertions` entry. `activeManifest` is excluded.
- A reference that does not resolve is `hashedURI.missing`; a reference whose hash differs, or that has no `hash`, is
  `hashedURI.mismatch`. A reference to an assertion in the list of redacted assertions is not checked.
- For the action rules of 14.10.4.2.4, a "valid hashed URI" is one that resolves to an assertion box; whether its hash
  matches is reported separately by the rule above. A URI that names an assertion in the list of redacted assertions
  counts as resolving to a redacted ingredient.
- "A `c2pa.soft-binding` assertion present in the manifest" means one referenced by the claim (with or without an
  instance suffix).

## E12. Actions (14.10.1.2, 14.10.4.2.4)

- The 14.10.1.2 rule counts the `c2pa.created` and `c2pa.opened` actions in the first actions assertion of
  `created_assertions` and in the first actions assertion of `gathered_assertions`, together. Anything other than
  exactly one is `assertion.action.malformed`. When the claim references no actions assertion at all, the result is
  `claim.actions.missing` alone.
- `c2pa.opened` needs exactly one ingredient reference. `c2pa.transcoded`, `c2pa.repackaged` and `c2pa.deleted`
  are checked only when their `ingredients` field is present.

## E13. Ingredients (14.11)

- An ingredient manifest is validated with the claim signature hash method when any redacted assertion, anywhere in
  the lineage, belongs to it, and with the manifest hash method otherwise.
- Whichever method is used, every ingredient manifest reached is itself fully validated (14.6 to 14.10, not 14.12),
  and its codes go into its own results. A manifest reached more than once is validated once.
- A v3 ingredient assertion with `activeManifest` but no `validationResults` is `assertion.ingredient.malformed`.
- When an ingredient's `activeManifest` names a manifest that is not in the store, the result is
  `ingredient.manifest.missing` (or, under the claim signature method, `ingredient.claimSignature.missing`) in the
  manifest that holds the ingredient assertion; the recursion's `claim.missing` has no manifest to hold it and is not
  reported.

## E14. Content binding (14.12.1)

- The exclusion range that covers the store is the one whose `start` is the offset of the first byte of the store's
  carrier: the first C2PA APP11 segment's marker in JPEG, the `caBX` chunk's length field in PNG. Its `length` must equal
  the carrier's whole length (markers, segment lengths, packaging headers, chunk type and CRC included). If no range
  starts there, or the length differs, the result is `assertion.dataHash.mismatch`. When the active manifest is an update
  manifest, that length is replaced by the current carrier length and later ranges shift as 14.12.1.1 describes.
- Exclusions that are not well formed (a value that is not an unsigned integer, a negative value, or a range ending
  after the next one starts) are `assertion.dataHash.malformed`, and nothing more is checked.
- When the check reaches the exclusions, finds them well formed, and they include any range other than the store's,
  `assertion.dataHash.additionalExclusionsPresent` is reported, whatever the later result.
- The checks of 14.12.1.1 run in this order and the first failure ends the content check: hash algorithm, exclusion
  form, presence of `hash` and of the store's range, the store range's length, ranges past the end of the asset, the
  hash itself.

## E15. Locating the store (14.5, Appendix A)

The store is the JUMBF superbox with type `c2pa` and label `c2pa`. In JPEG it is reassembled from the APP11 segments
with the same box instance number, in packet sequence order; in PNG it is the payload of a `caBX` chunk. When the asset
holds more than one such store, it is treated as having none. The store's APP11 segments must be contiguous: when
another segment sits between them, no exclusion range can match the store's carrier (E14).

- JPEG: marker segments are read from the start of the file up to the first SOS (`FF DA`) or EOI (`FF D9`) marker;
  APP11 segments after that belong to no store. An APP11 segment takes part when it is at least 16 bytes long, starts
  with `JP` and carries a `jumb` box header. Segments are grouped by `En` and ordered by `Z`, segments with equal `Z`
  keeping their file order; `Z` need not start at 1 or be consecutive. The box header is taken from the first segment
  in that order. A group is a store when its reassembled payload starts with a description box of type `c2pa`
  labelled `c2pa`.
- PNG: chunks are read from the signature up to `IEND`, or up to a chunk whose length runs past the end of the file;
  chunk CRCs are not checked. A `caBX` chunk is a store when its data is a `jumb` box whose description box has type
  `c2pa` and the label `c2pa`.
- A located store is usable when it parses as JUMBF from its first byte to its last (FORMATS.md): the outermost box is
  the `c2pa` superbox and fills the whole carrier payload; every box length fits inside its parent; every superbox
  starts with a description box of at least 17 bytes whose label, when the toggle says one is present, is UTF-8 ending
  in a zero byte, and whose ID, signature and private box fit inside it. It must also hold at least one manifest
  superbox (type `c2ma`, `c2md`, `c2um` or `c2cm`). A structural error anywhere in the store, inside a manifest included,
  makes the whole store unusable: the report then lists no manifests, `states` is empty, `activeManifest` is `null`
  and the verdict is `NoCredentials`.
- The active manifest is the last manifest superbox in the store. When its label is also the label of another
  manifest superbox, no manifest is validated: every manifest is listed with empty results and `signature` `{}`,
  `states` is empty, `activeManifest` is `null` and the verdict is `Invalid`. Any other manifest whose label is shared
  cannot be reached by URI, and its claim is not read (`claim.v2` and `signature` are `{}`).
- A JUMBF URI is resolved one label at a time from the store superbox. A step resolves only when exactly one child
  superbox has that label, so a label shared by sibling superboxes resolves to nothing. A URI that contains `..` does
  not resolve.

## E16. Things that do not stop validation

A rejection does not end validation: every check of Chapter 14 that can still run is run and reported. The only cases
where checks are skipped are those named above (E3, E4, E7, E14, E15) and these: when a manifest's claim is missing,
duplicated or not well-formed CBOR, that code is its only entry; when the claim signature box is missing,
`claimSignature.missing` is the only signature-related entry; when the claim signature box does not hold a decodable
`COSE_Sign1_Tagged` structure, `claimSignature.mismatch` is the only signature-related entry.

## E17. The claim (14.6)

`claim.malformed` is reported once, on the claim box, when the claim map has no text `instanceID`, has no `signature`
member, has no array `created_assertions`, or has no map `claim_generator_info` with a text `name`. No other claim
field is type-checked.

## E18. Times

Every time read from an assertion or from the trust file is an RFC 3339 date-time: `YYYY-MM-DDThh:mm:ss`, an optional
fraction of a second, and `Z` or an offset `+hh:mm`/`-hh:mm` (the letters `T` and `Z` in either case). A leap second
(`60`) and every other form or type are not a time. An action time may also be a map whose `value` member holds the
time (the bounded form of 2.5), and a text time may carry CBOR tag 0.

- An action with both `whenStart` and `whenEnd` is `assertion.action.malformed` when either of them is not a time, or
  when the start is later than the end.
- `assertion.metadata.malformed` for `processStart` and `processEnd` is reported only when both are times and the start
  is later than the end.

## E19. What is not checked

Icon references (the `icon` of `claim_generator_info`, of an action's `softwareAgent`, and of action templates) are
neither resolved nor checked, and produce no status code.

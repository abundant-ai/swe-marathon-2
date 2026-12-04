# Examples

Each folder holds an asset, its trust file and the report this deployment expects for it, produced with

    validator/bin/c2pav ASSET --trust trust.json --now 2027-01-15T00:00:00Z

`validationTime` and `jsonGenerator` in the expected reports are free.

- `01-camera-capture`: A photo straight from a newsroom camera, time-stamped, with the camera key's OCSP response stapled.
- `02-edited-photo`: The camera photo above opened in an editor, cropped and colour-corrected, then exported.
- `03-generated-illustration`: An illustration produced by an image model and signed with a post-quantum key.
- `04-social-card`: A PNG social card made from an empty canvas with two stock graphics placed on it.
- `05-caption-update`: The edited photo again, after the copy desk added a caption without touching the pixels.
- `06-archived-signer`: A photo signed two years ago with a certificate that has since expired; the signature was time-stamped while the certificate was valid.
- `07-retouched-after-signing`: A portrait whose pixels were retouched after it was signed, without a new manifest.
- `08-unknown-publisher`: A wire photo signed by a publisher whose CA is not on this deployment's trust list.
- `09-archive-scan`: A scanned document image signed by an archive that uses document-signing certificates, which this deployment accepts under its own anchor.
- `10-freelancer`: A photo from a freelancer whose certificate the desk added to its private credential store.
- `11-revoked-device`: A photo from a camera whose key was later reported stolen; the stapled OCSP response says revoked.
- `12-location-redacted`: A source's photo republished with its location metadata redacted from the original manifest.
- `13-two-generations`: A photo edited twice by two different desks.
- `14-unlisted-time-stamp`: A photo time-stamped by a service that is not on the TSA trust list; the signer's certificate is still valid now.
- `15-altered-original`: An edited photo whose embedded original manifest was altered after the edit was signed.
- `16-missing-history`: An export whose actions list is missing the step that created or opened the image.
- `17-broadcast-still`: A still from a broadcast feed, signed with RSA-PSS, with a stapled OCSP response but no time stamp.
- `18-metadata-only`: A plain JPEG with XMP metadata and no Content Credentials.
- `19-edited-flawed-source`: An edit of a photo whose own manifest has an assertion problem that the editing tool did not flag when it took the photo in.
- `20-expired-contributor`: A social card with a contributed graphic whose signing certificate expired after the card was made; the graphic's signature has no time stamp.
- `21-redaction-not-applied`: A republished photo whose manifest says the source's location metadata was redacted, while the source manifest still holds it.
- `22-borrowed-time-stamp`: A photo carrying a time stamp that was issued for a different signature, signed with a certificate that has expired since.
- `23-disputed-source-record`: An edit whose ingredient record says the source's signing certificate was revoked; the source's own credentials say otherwise.

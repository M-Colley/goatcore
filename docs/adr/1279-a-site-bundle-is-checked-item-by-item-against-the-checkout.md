# ADR 1279 — A site bundle is checked item by item against the checkout, and its own signature is optional

| Field | Value |
|---|---|
| Status | Accepted (2026-11-29). Decided by the program coordinator under the maintainer delegation of that day, which asked that open decisions be made now, reversibly, for later review; the maintainer reviews it afterwards. Reverting this change returns it to Proposed. Built in part: an image is trusted only by its pin's digest, and `goatbuilder bundle` builds from a checkout (decisions 1 and 3; #1622, #1643); a package only through `apt`'s signature chain from the archive's unchanged `InRelease` (decision 1; #2087, #2115, #2239); a binary only when it matches the checksum the checkout declares (decision 1; #2144, #2155, #2231); the bundle's optional signature, `--sign`, and its check by a run (decision 4; #2654); the refusal of a download with no declared checksum by the bundle build, naming its task (decision 5; #2021, #2443). Not built: the release path's signed bundle of the public example goatnet |
| Date | 2026-11-29 |
| Repo scope | goat core (goatbuilder, the image pre-pull, the roles that install packages or download binaries) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1277](1277-one-signed-site-bundle-is-the-cold-start-artifact.md) (decision 3: who builds a site bundle, and what makes it trusted) |
| Related | [`site-bundle.md`](../design/site-bundle.md) (the design) · [issue 1565](https://github.com/USAREUR-AF/goatcore/issues/1565) · [issue 1489](https://github.com/USAREUR-AF/goatcore/issues/1489) |

## TL;DR (for a layperson)

A site bundle is one folder holding all the software a new site would
otherwise download during its stand-up. ADR 1277 said only the release
process would build it and sign it. Operators need to build one for their own
goatnet before a visit, which a release signature cannot cover. This record
decides that the tool checks every item in the bundle against what it already
trusts: image fingerprints in the pin table, Ubuntu's own signatures on its
packages, and the checksums the roles declare. A bundle then needs no
signature to be safe. If someone tampers with an item, the item no longer
matches and is refused. An operator may still sign a bundle so a recipient
knows who built it.

## Context

ADR 1277 decision 3 says: the release path produces the site bundle, signs it
keylessly as a release file, and `goatbuilder` verifies that signature. That
covers the public example goatnet, whose bundle the release path can build.
It does not cover the case issue 1565 asks for: an operator building a bundle
for their own goatnet and site at their desk, the day before a visit. A
private goatnet's pin table is not in the public release path, and the
keyless signature names the release workflow, not an operator.

Every item a bundle carries already has a check that does not depend on the
bundle:

- the pin table, which phase 1 checks as signed intent, names each image by digest;
- Ubuntu's archive signs its `InRelease` index, which lists the digest of each
  package index, which lists the digest of each `.deb`, and the hosts' `apt`
  verifies that chain with the key the OS ships;
- a role that downloads a binary declares its checksum or verifies it as a
  signed release with the `release-file` role.

## Decision

1. **Item by item.** `goatbuilder` and the hosts trust a site bundle's contents
   only through the checks above: an image only if its digest is the one the
   run's pin table names, a package only through `apt`'s signature chain from
   the archive's unchanged `InRelease`, and a binary only if it matches the
   role's declared checksum or passes the `release-file` verifier. An item that
   fails its check is refused, not fetched in its place without saying so.
2. **The manifest is an index, not a trust root.** `manifest.json` lists the
   items for the coverage check and for people. Nothing is trusted because the
   manifest lists it.
3. **Anyone may build a bundle.** `goatbuilder bundle <env> --site <site>`
   builds one from a checkout, on any machine. The release path builds the
   public example goatnet's bundle the same way.
4. **The bundle's own signature is optional.** An operator may sign a bundle
   (`--sign`) and a recipient may check it, to know who built it. A run does
   not require it. The release path signs the example goatnet's bundle
   keylessly, as ADR 1277 decided.
5. **No unchecked download.** A binary a role downloads with no declared
   checksum and no `release-file` verification is refused by the bundle build,
   naming its task.

ADR 1277's other decisions stand: one artifact, stateless, three sources in
one order, the cloud as storage only, the pre-pull as consumer, and the same
bundle for a rebuild.

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| Keep decision 3: only the release path builds a bundle, and its signature is required | No operator could build a bundle for their own goatnet, which is the case issue 1565 is about |
| Require an operator's held-key signature on every bundle | Adds a key ceremony and a second signature scheme for no added protection: every item is already checked against the checkout, and a stolen operator key could sign a bad bundle that an item check would still refuse |
| Trust the manifest's digests once the manifest is signed | Moves the trust from the checkout to whoever signed the manifest; a bundle built from a different pin table would then pass |
| Rebuild the package indexes for only the included packages, and sign them with a goatnet key | Replaces Ubuntu's signature with one the site must also trust and protect; keeping the archive's own indexes needs no new key |

## Consequences

**Positive.** An operator can build, copy or carry a bundle without a key.
A tampered or swapped item is refused when it is used, wherever the bundle has
been. The trust root stays the checkout and its pin table, which every run
already depends on.

**Negative.** A bundle's integrity as a whole (that nothing is missing) is not
proven by a signature: the coverage check of `standup --offline --bundle`
does that before phase 1, against the run's own pins and roles. Every binary
a role downloads declares its checksum or goes through `release-file`; the
bundle build refuses one that doesn't and names its task.
Package indexes in a bundle are as current as their fetch: an offline run
installs packages as of the bundle's date, and its result says how old they
are.

## Assessor view (SCA-R)

This is software and firmware integrity (NIST SP 800-53 SI-7, CM-14 signed
components; SP 800-171 3.4.8 and 3.14.1): each component is verified against a
reference the system already controls (the signed pin table, the vendor's
archive signature, a declared checksum) at the point of use, not against the
carrier. The carrier may be untrusted media, which supports an air-gapped
site (SC-7 boundary) without adding a key to manage. The residual risk is an
incomplete bundle, which the pre-phase-1 coverage check refuses in offline
mode, and stale packages, which the run reports by age.

## Trigger conditions for revisit

- A component is distributed with neither a digest pin nor a vendor
  signature nor a checksum the role can declare.
- Ubuntu's archive changes its signing so a partial mirror's unchanged
  `InRelease` no longer verifies.
- A deployment's policy requires a signature on removable media as such,
  whatever its contents.

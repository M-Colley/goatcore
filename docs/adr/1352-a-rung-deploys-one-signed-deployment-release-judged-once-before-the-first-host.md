# ADR 1352 — A rung deploys one signed deployment release, judged once before the first host

| Field | Value |
|---|---|
| Status | Proposed — designed, not built. The per-run pin it extends (`GOAT_FRESH_SOURCE_TRUNK`) is built for `deploy-component.sh`, `goat-standup.sh` and `goatbuilder` |
| Date | 2026-12-17 |
| Repo scope | goat core (`ops/scripts/fresh-source.sh`, `ops/scripts/lib/source_of_record.py`, `ops/scripts/ansible-preflight.sh`, goatbuilder `deploy`, the `rollback-ledger` role, `ops/pins/fleet-pins.yaml`); every overlay repository that deploys an assembled tree |
| Amends | [ADR 1120](1120-release-graduation-ladder.md) (a rung takes a deployment release, and the digest check reads the lower rung's ledger history) · [ADR 1060](1060-universal-deploy-rollback-ledger.md) (each host also keeps one record of the releases deployed to it) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1173](1173-release-candidate-tags-trigger-affected-flow-validation.md) (release candidates) · [ADR 1201](1201-two-avenues-scripts-documented-cli-supported.md) (both avenues) · [ADR 1231](1231-one-development-branch-and-a-stable-line-that-follows-releases.md) (whole-tree releases) · [ADR 1252](1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md) (release signers) · [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md) (SBOM and provenance) |

## TL;DR (for a layperson)

A goatnet is updated in steps, first on a test goatnet and last in production. Today each step is
built from whatever the newest approved files are at that moment, so a change approved by someone
else halfway through can stop the update. Under this decision, an update is one signed, named release. Every
step installs that same release, its signature is checked once before any machine is touched, and
no change approved afterwards alters it.

## Context

A deployment runs an assembled tree: goatcore at the commit in `goatcore.ref`, the optional public
layers at the commits in `goatstuff.ref` and `goatrodeo.ref`, and an environment overlay copied over
them. `source_of_record.py check` accepts the tree only when its overlay commit is not behind the
overlay's `main` in anything but `docs/`. The reason is sound: a role or `group_vars` file rendered
from an older tree removes from the host what a newer change added, and the play reports success.

The comparison is with a branch that keeps moving. `deploy-component.sh` judges the tree once and pins
the answer for the plays it starts. A rung that runs several commands, such as component deploys followed by
separate plays, fetches `main` again for each command outside that pin. A merge between two of them
refuses the second as stale (GB-064), with some hosts already changed. A rung started days after the one
below it cannot use the tree the lower rung proved, because `main` has moved; it uses a newer tree
whose pins the lower rung never ran.

`goatcore.ref` may name any commit, including one that belongs to no release. Such a commit has no signed
record of what was built from it.

## Decision

1. **A deployment release is a signed tag in the overlay repository.** The tag is
   `deploy/v<YYYY>.<MM>.<DD>.<n>`, annotated and signed, on a commit of the overlay's `main`. That
   commit holds `goatcore.ref`, `goatstuff.ref`, `goatrodeo.ref`, every image digest in
   `ops/pins/fleet-pins.yaml` and every `group_vars` file, so the one name fixes everything a deploy
   reads. A tag ruleset on the overlay repository refuses moving or deleting it.

2. **`goatcore.ref` names a goatcore release, or a security fix built on one.**

   **A release.** The commit is the one a `goatbuilder/v*` release was built from, a release candidate
   included. The proof is the release's keyless certificate: its signer is in `RELEASE_SIGNERS` or is the
   configured addition (ADR 1252), and its source repository digest (Fulcio extension
   1.3.6.1.4.1.57264.1.13) equals `goatcore.ref`. The release's provenance and SBOM attestations are
   checked as ADR 1318 decision 6 says. Images, those from the other layers included, are checked by
   digest under the same decision.

   **A security fix before disclosure.** The commit is on a private security branch and belongs to no
   release. The overlay then declares, beside `goatcore.ref`, the release commit the branch starts from
   and the name of the fix's train. The check proves the base as above, requires `goatcore.ref` to
   descend from it, and shows the train's name in the run's output and in each host's record. The fix's
   images come from a private security builder. Their pin rows name that builder, and the overlay
   configures the builder's signing identity. Until goatbuilder requires that builder's attestations, an
   image is accepted by its digest, and the signer of the deployment release answers for that digest.

   **A declared patch.** An overlay may instead declare a pre-disclosure patch by its digest
   (`embargo/<id>/patches.sha256`). `source_of_record.py` already accepts such a tree only as the pinned
   commit plus exactly the declared patches. The tagged commit holds that declaration, so the tag fixes
   the patch too. `goatcore.ref` is a release commit, and the images follow the rule for the private
   security builder.

3. **The tag's signer is checked against a list the tag cannot change.** The overlay's `main` carries
   the allowed signers of deployment releases. The check reads that list from the fetched `main`, never
   from the tagged commit, so a release cannot admit its own signer. Removing a signer from the list also
   stops that signer's releases that are still climbing; a new tag by another listed signer continues.

4. **The release is judged once, and the result covers the whole run.** The command that starts a run
   verifies, before the first host, the tag and its signer, that the tagged commit is on the overlay's
   fetched `main`, the goatcore commit under decision 2, and the tree's bytes. It passes the release name
   and commit to every command it starts, whatever that command is. Those commands check the tree's bytes
   against the same commits and fetch nothing.

5. **A deploy moves forward from what the host runs, in place of "not behind `main`".** Each host keeps one
   release record, `/var/lib/goat/deployment-release.jsonl`, beside the per-component ledgers. Every
   command run from a deployment release, a play that changes no component included, writes a row there
   through the `rollback-ledger` role: the release, its overlay commit, the command (the component or the
   play) and the state. The row says `started` before the first change and `complete` when the command
   has succeeded on that host. A rollback writes a `rolled-back` row.

   Before the first host, the run compares the release's commit with the commit in the newest row of each
   targeted host, whatever that row's state. A host where a newer release stopped halfway therefore
   refuses the older one.

   | The host | The run |
   |---|---|
   | records the release's commit or an ancestor of it, or is new and has no record | goes ahead |
   | records a descendant of it | is refused: the host has a newer release |
   | records a commit that is neither, such as one deployed from a branch that was squash-merged | is refused, naming the commit; `--replace-source <commit>` with a reason and a name lets the release replace that one commit, and the new row keeps all three |
   | answers, but its record cannot be read | is refused |
   | does not answer | leaves that host out, changes the others, and ends as incomplete, naming the host |

   A host with no release record yet is compared by its component ledgers: every overlay commit that a
   component's newest row names has to pass the same table. A host left out is compared from its own
   record when it answers again. A host that the overlay keeps out of the target groups is not compared.
   Going back is `rollback`, which runs from the release the hosts record and puts back a component's
   earlier image; it is never a deploy of an older release.

6. **Every rung of one change deploys the same release.** The ladder gate judges one command at a time, as
   it does today. It lets a command run on a rung when every host that the command targets on the rung
   below has a `complete` row for the same command and the same release. It reads the whole record, for
   the digest check too, so a newer release on the lower rung does not stop an earlier one that is still
   climbing. A later `rolled-back` row for that command and release withdraws it: it climbs no further. A
   fix found on any rung is a new release that starts at the lowest rung. On one goatnet, once the later
   of two releases has run, the earlier one is refused by decision 5. The two recorded ways past the
   ladder gate, an open hotfix record and `--skip-rung` with a reason and a name, stay; both still deploy
   a deployment release, and `--skip-rung` is also the way up when a lower-rung host stays unreachable.

7. **A goatnet asks for this in its declaration.** `deploy_from: release` on the goatnet's row in
   `ops/pins/fleet-pins.yaml` makes decisions 1 to 6 mandatory for it. Without the field, the goatnet is judged
   against `main` as before. The field is read from the overlay's fetched `main`, so a tree cannot drop
   it to avoid the check.

8. **Both avenues run the one check.** It lives in `fresh-source.sh` and `source_of_record.py`, which
   `goatbuilder deploy` and the scripts already call (ADR 1201). The assemble step takes the tag and
   writes it to the tree's `.goat-assembled` marker as `overlay_release=`.

9. **A site with no uplink uses the same rules on carried data.** The tag, the overlay's `main` with the
   signer list, and the release's attestations arrive with the bundle, and the carried `main` takes the
   place of the fetched one. The signature and the forward check run in full. The run is recorded as
   offline, because nothing confirmed that the signer list is the newest one. The site cannot read the
   records of the rung below, so its run uses `--skip-rung` with a reason and a name.

### When a check fails: failure and rollback

Every refusal happens before the first host is touched, carries its own code in
`ops/errors/catalog.yaml` and names the fix.

- **The tag is missing, unsigned, or signed by someone not on the list.** The run stops. The fix is a new
  tag signed by a listed signer.
- **The tagged commit is not on the overlay's `main`.** The run stops and names the commit. The fix is to
  merge the change and tag the merged commit.
- **`goatcore.ref` is neither a release commit nor a declared security fix on one, or an attestation does
  not verify.** The run stops and names the commit or the digest. The fix is to cut a release candidate
  and move the ref, or to declare the base release and the train.
- **A host records a newer release.** The run stops and names the host and both releases. The fix is to
  deploy the newer release.
- **A host records a commit outside the release's history.** The run stops and names the commit. The fix is
  to check that the release holds what that commit changed, then run again with `--replace-source`.
- **A host's record cannot be read.** The run stops and names the host. The fix is to repair the record on the host.
- **A play fails with some hosts changed.** Running the same release again continues from the same tree,
  since nothing it reads has moved. Going back is `goatbuilder rollback` for each changed component.
- **The check itself is defective.** Removing `deploy_from: release` from the goatnet's row, by a reviewed
  change to the overlay's `main`, returns that goatnet to the comparison with `main`.

## Alternatives considered

- **Pass the existing pin to every command of a rung and change nothing else.** It stops a merge from
  breaking one run. The next rung still deploys a newer tree than the one the rung below proved, and
  nothing is signed. It is the first step of building this decision.
- **Freeze merges to the overlay while a rung runs.** Every other change waits for the slowest rung, and
  one merge that misses the freeze breaks the run.
- **Pin a goatcore release only.** The overlay holds the image digests and `group_vars`, and it is the
  part that moves most often.
- **Build the assembled tree into one signed archive.** It gives the same guarantee, and adds an artifact
  holding private configuration that has to be stored and protected. The tag names the same bytes in a
  repository that already has access control.
- **Sign the tag with a keyless workflow identity only.** A private overlay repository
  cannot use it without writing its name to a public transparency log. An SSH or OpenPGP signature on a tag verifies
  offline with `git verify-tag`.

## Consequences

**Positive.** A merge to any repository cannot stop or change a run in progress. Production installs the
bytes the lower rungs proved. A host's release record names one signed release, so "what is running here"
has a one-line answer. The forward check compares with what the host has, so it also catches a tree that
is current with `main` and older than the host, which happens after a deploy from an unmerged branch.

**Negative.** A goatcore change reaches a goatnet only after a goatcore release or release candidate is
cut, so candidates are cut more often. A signer list has to be kept. An urgent change merged while a
release climbs the ladder waits for the next release or replaces it. A goatnet that turns the
field on compares each host by its component ledgers once, so a host last deployed from an unmerged branch
needs one `--replace-source` run.

## Assessor view (SCA-R)

This implements NIST SP 800-53 CM-3 (configuration change control: one approved, named change per
deployment), CM-5 (access restrictions for change: the signer list), CM-14 (signed components), SI-7
(integrity checked before use) and SR-4 (provenance). The evidence is the signed tag, the release's
attestations and the ledger row on each host. Residual risk: a holder of a listed signing key can
release any reviewed commit of `main`. The compensating controls are the review every `main` commit
needs, the tag ruleset and the named approval each production rung needs.

## Trigger conditions for revisit

- An overlay repository needs two people to sign one release.
- A deployment release must carry a layer that has no commit to pin.
- The forge can attest a private repository's tag with a certificate goatbuilder verifies offline.

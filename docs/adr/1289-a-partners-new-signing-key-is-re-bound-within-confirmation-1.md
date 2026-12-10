# ADR 1289 — A partner's new signing key is re-bound within confirmation 1, one peering's seed at a time

| Field | Value |
|---|---|
| Status | Accepted (2026-12-04). Decided by the program coordinator for the operator, under the operator's engineering delegation. Designed in [`federation-key-rotation.md`](../design/federation-key-rotation.md) §5; the stage and the partner's re-binding are built in later changes |
| Date | 2026-12-03 |
| Deciders | operator |
| Repo scope | goat core (`crates/goatbuilder/src/federate/confirm.rs`, `crates/goatbuilder/src/federate/rotation.rs`, `ops/federation/standup/directory.py`, `docs/design/federation-key-rotation.md`) |
| Amends | [ADR 1229](1229-a-partners-new-package-is-confirmed-within-confirmation-1.md) (its incoming-package path also carries a package signed by the partner's new key, as a re-binding) · [ADR 1225](1225-federation-belongs-to-goatbuilder-one-command-one-decision.md) decision 3 (confirmation 1 also covers re-binding a partner's key) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1170](1170-federation-growth-by-corroborated-party-roster.md) (a channel is a cache of the binding, never its source) · [`federation-package-spec.md`](../design/federation-package-spec.md) §5 (a key change takes the first binding's path) · [`federation-key-rotation.md`](../design/federation-key-rotation.md) §2 (K1, K8), §5, §7 item 5 · [`peering-directory-service.md`](../design/peering-directory-service.md) (the Write row: a new key only through the key it replaces) |

## TL;DR (for a layperson)

Each party in a peering signs what it publishes with a private key, and its partner checks the signature against the matching public key, which the two operators read to each other on a phone call when they first set up the peering. This record decides how a party changes that key later. The party rotating its key runs one command for one peering. Its partner receives the new key only through the same phone call: the operators read the new key and a fingerprint of the new signed package to each other, and only then does the partner's software accept it. A directory that carries the new package never decides on its own that it is genuine. If the same key also signs the party's other peerings, the command refuses and names them, so no partner is surprised by a key it never agreed to.

## Context

The package specification already sets the rule: "A party rotating its key does so through the same human-approved path as the first binding … Where a directory is in use it may carry the rotation, and an update published that way must also be signed by the key it replaces" ([`federation-package-spec.md`](../design/federation-package-spec.md) §5). The rotating side's half of that is built: phase 5's directory step publishes the first write under a new key signed by the seed it replaces (`FED_PREVIOUS_SIGNING_KEY`, GB-285), and the directory service accepts a different key only through such a write. A probe on the pinned directory release, run 2026-12-03, showed both: without the previous seed nothing is published (GB-285), and with it the directory binds the new key.

The partner's half is not decided. ADR 1229 lets a partner's phase 5 take a new package only when it verifies under the key already bound, so a package signed by a new key is never offered: the directory step fails its upload signature and saves nothing (the same probe), and a package left by hand is refused (GB-191). Phase 5 binds a key given by `--partner-key` only against the package already on disk, which is the old one. `goatbuilder federate rotate <partner> signing` is therefore refused (GB-189), and the key-rotation scenario marks the partner's step BLOCKED.

The directory binds one key per party (K8 is the same seed as K1), while a party may run several peerings. A key rotated for one peering moves the directory's binding for every peering that publishes under the same seed.

## Decision

1. **A package from the partner signed by a key other than the bound one is a re-binding, and it travels the incoming-package path of ADR 1229.** The directory step saves it at `<work>/theirs.incoming.json`, with a marker naming the new key, only when it verifies (package signature and upload signature) under the key the directory now binds for that party. Otherwise it is refused as today. It is never placed by the directory step. On the hand path, a person leaves it at the same place.
2. **Phase 5 places it only when a person gives both values read aloud on the call:** the partner's new verifying key (`--partner-key`, or typed at a terminal) and the new package's digest (`--accept-partner-package`, or `yes` at a terminal), and the package must verify under that key. Either value missing stops the run and names what is missing; either value wrong fails it (GB-191). `--yes` confirms neither. The swap is ADR 1229's: the old package is kept aside, the new one renamed over it, the place never empty. The ordering rules of ADR 1229 hold unchanged, so an older package is refused (GB-308).
3. **The keyring is rewritten with the new key, and the journal records the re-binding** (`partner-key-rebound`: the old key, the new key, the package digest, how each was given). From then on compose's check and every later run require the new key. A later key change is a new question.
4. **One rotation, one peering's seed.** `goatbuilder federate rotate <partner> signing` is refused, before anything changes, when another peering of ours signs with the same seed, and the refusal names those peerings (a new GB code). The operator rotates a shared seed by separating it first, or the refusal is widened by a later decision.
5. **The rotating side** keeps the previous seed aside (0600) for the directory hand-over, records the rotation (`<work>/rotation.json`, written once), runs from phase 3 and stops at confirmation 1 with its new key to read aloud. The previous seed is removed once the directory binds the new key, or at once on a peering with no directory. The new seed is the operator's, made by hand like the first (`init` will not invent one). The command surface, `rotate <partner> signing --new-seed <file>`, and the new GB codes are set out in `federation-key-rotation.md` §5.
6. **This is part of confirmation 1.** ADR 1225 decision 3 still has exactly two human confirmations, identity and admission. Identity now also covers "this is the partner's new key".

## Alternatives considered

| Alternative | Why not |
|---|---|
| **The partner repeats the first binding by hand:** remove the old package and keyring line, then run phase 5 as on first contact | No new code, and the call still happens. But the old package is gone before the new one is confirmed, the swap is not crash-safe, and ADR 1229's protections against an older or replayed package do not apply. The operator also edits the keyring by hand, which the one command exists to avoid |
| **Accept the new key because the directory reports a hand-over signed by the old key** | The directory is a cache of the binding, never its source (ADR 1170). The partner cannot check that signature: the directory verifies it and records it only in its own administrative log. A directory or a channel that is compromised would then decide who the partner is |
| **Rotate the seed for every peering that shares it, in one stage** | One decision, several partners. Each partner must re-bind on its own call, so the peerings would sit half-rotated until every partner acts, and one command would change trust with parties the operator did not name. It can be added later if separate seeds per peering prove impractical |
| **Generate the new seed in the command** | K1 is made by hand once and never invented by a tool (`init` refuses); a rotation keeps that rule rather than creating a second, weaker way to make a signing key |

## Consequences

**Positive.** A signing key can be changed without tearing down a peering, through the same call that bound it first. The partner keeps the old package until a person confirms the new one, so a crash, an older package or a replayed one leaves the peering as it was. A directory compromise cannot re-bind a key: it can only fail to deliver.

**Negative.** Each rotation needs a call per partner, as the specification requires. A party whose peerings share one seed must separate the seeds before it can rotate. Until the partner re-binds, the partner's next compose refuses our new package, while the running peering keeps carrying data (no data-path component reads the signing key) until the agreement's `expires`. Two new GB codes, a new journal record and a new marker file are maintained.

## Assessor view (SCA-R)

The decision keeps identity binding a human, out-of-band act (IA-5 authenticator management, SC-12 cryptographic key establishment and management): a new verifying key is accepted only when read aloud between the operators, never because a network service vouches for it. The previous key is retained only as long as the directory hand-over needs it, with restrictive permissions (SC-12, MP-6 for its removal). Each re-binding is journaled with the old and new keys and how each was confirmed (AU-2, AU-3). The residual risk is a party that loses its previous seed before the hand-over: the directory's operator then clears the entry by hand (GB-285's fix), which is logged by the directory and still requires the call to re-bind. No waiver is needed.

## Trigger conditions for revisit

- A deployment needs one seed across several peerings and cannot separate them (decision 4).
- The directory service starts serving the hand-over statement signed by the previous key, so that a partner could check it as corroboration (never as the source of the binding).
- The package specification changes how a verifying key is bound (§5.1).

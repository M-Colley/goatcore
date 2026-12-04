---
heading: For someone deploying
title: "Changed: rotate <partner> ca prints where our CA's rotation stands and checks each stage"
---

`goatbuilder federate rotate <partner> ca` no longer refuses outright (GB-282).
With no stage word it prints where our CA's rotation stands on that peering and
the next stage (ADR 1242), and changes nothing. A stage word (announce, switch,
retire, gap or distrust) has its preconditions checked before anything runs:
announce needs a package v2 peering and `--next-ca` with our next CA's
certificate alone; switch needs the agreement both sides confirmed to name it;
retire needs every leaf our hosts present to be issued by it; gap is for a v1
peering or, with `--compromised`, a CA that may be compromised. A failed
precondition is GB-318. The stages' runs are not in this release: a stage
whose preconditions hold is refused with GB-189. An unknown stage word is
GB-282, whose title is kept from the release that refused every `ca`.

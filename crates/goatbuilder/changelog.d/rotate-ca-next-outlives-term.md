---
heading: For someone deploying
title: "Changed: rotate <partner> ca announce and gap need a next CA that outlives the agreement"
---

`--next-ca` must stay valid for the longer of the rest of the agreement's term
(to the end of the day its `expires` names) and the term the next agreement is
offered for (`term_days` in the declaration, `federation.toml`), plus a leaf's
lifetime (`FED_LEAF_DAYS`). A shorter one, an agreement on disk whose term
cannot be read, or a declaration whose `term_days` cannot be read, is refused
(GB-318) before anything is written.

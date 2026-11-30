---
heading: For someone deploying
title: "Changed: the output never carries a credential value, at any level or in any log"
---

Every line the tools under goatbuilder print is redacted before it reaches the
terminal, the run's `output.log` or a per-command log: the tokens the run
minted or loaded, NetBird setup keys and access tokens, GitHub tokens and
private keys each read `[credential withheld]`. Phase 6's single-use setup key
is kept in no log and never shown unless you ask: `goatbuilder standup
--show-setup-key` shows it once, at the end of the run, on a terminal only (and
is refused off one, GB-434). Without the flag, make a key in the NetBird
dashboard under Setup Keys.

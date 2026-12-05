---
heading: For someone deploying
title: "Changed: a checkout script that fails during bundle is GB-587, which names the Python packages it needs"
---

`goatbuilder bundle` and the offline check of `standup --bundle` read what the site
needs from the checkout's own scripts. When one of them fails or prints no list, the
refusal is now GB-587, with the script's own error. `goatbuilder explain GB-587` names
the Python packages the scripts import: pyyaml, and jinja2, which ansible-core brings.
These failures used to carry GB-244, which is about a configuration file that cannot be
read.

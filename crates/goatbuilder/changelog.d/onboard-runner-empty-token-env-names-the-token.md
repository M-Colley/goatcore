---
heading: For someone deploying
title: Fixed: the onboard runner's env file names the NetBird token when onboard_runner_netbird_token_env is empty
---

The onboard runner reads its NetBird API token from the variable its env file names
with `onboard_runner_netbird_token_env`. When that was empty, the line had no name and
set no variable, so the runner had no token. An empty value now names the token by the
founder-first rule: `<FOUNDER>_NB_API_TOKEN` at a joining site, the site's own
`<SITE>_NB_API_TOKEN` elsewhere (#2417).

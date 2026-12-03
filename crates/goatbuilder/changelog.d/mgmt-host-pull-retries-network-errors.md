---
heading: For someone deploying
title: Fixed: the management stack's deploy tries an image pull again when the registry does not answer
---

The management stack's `docker compose pull` (`mgmt-host.yml`) now tries again, up to four more times 15 s apart, when the network or the registry does not answer: a timeout, a reset or refused connection, a name that does not resolve, rate limiting, a 5xx. Any other error, such as an unknown manifest or a refused login, stops at the first try, and the last error still names the image. `mgmt_host_pull_retries` and `mgmt_host_pull_delay` change the count and the wait. (#1927)

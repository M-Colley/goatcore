---
heading: For someone deploying
title: "Changed: a release component's download is tried again after a passing network or server failure"
---

When `deploy`, `verify`, `fastlane` or `join-node` fetches a release
component's files from GitHub, or reads its attestations, a request that gets
no answer, is cut off, or is answered 429 or 5xx is tried again, up to four
times, after waits of 2, 4 and 8 seconds. Any other answer, such as 404, is
final. What arrives is verified exactly as before.

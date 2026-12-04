---
heading: For someone deploying
title: "Added: the directory step uploads our next CA beside the current one"
---

When our package (v2) announces the CA that will issue our leaves next
(ADR 1242), phase 5's directory step uploads both CA certificates, current
first, from `FED_CA_CERT` (a bundle holding both) or with the next one in
`FED_NEXT_CA_CERT`, and reads both fingerprints aloud. A set it cannot complete
uploads no CA, naming the missing one. A v1 package uploads its one CA as
before. Nothing yet makes our package announce a next CA.

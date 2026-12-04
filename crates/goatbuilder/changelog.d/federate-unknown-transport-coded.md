---
heading: For someone deploying
title: "Changed: federate's refusal of an unagreed transport carries GB-553"
---

When the signed agreement selects a transport this checkout has no play for,
`goatbuilder federate` phase 11 refuses and opens neither transport, as
before. Its phase label, and so the failed row a run prints, now carries
GB-553, which names the transports there are plays for and how to resume.

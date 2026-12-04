---
heading: For someone deploying
title: "Fixed: goatbuilder federate runs from a checkout at its release tag"
---

A federation run from a checkout at the goatbuilder release tag, as the
federation runbook asks, stopped at phase 2 with GB-064: each play judged the
tag against the trunk's main, though `goatbuilder standup` accepts the same
checkout. `goatbuilder federate` now judges the checkout once before its first
phase, as standup does, and every play is judged against the commit that check
passed. A checkout behind main is still refused.

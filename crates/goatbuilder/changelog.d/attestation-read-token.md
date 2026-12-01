---
heading: For someone deploying
title: "Changed: a release's attestation read sends a GitHub token when the environment holds one"
---

Phase 3 of `join-node` reads a release component's attestations from GitHub's
attestations API. With `GITHUB_TOKEN` (as a CI job has) or `GH_TOKEN` set, the
read now sends it, to `https://api.github.com` alone, so it is not held to the
rate limit that unauthenticated reads from one address share. Public
attestations still need no token.

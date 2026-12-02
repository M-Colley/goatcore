---
heading: For someone deploying
title: Added: join-node deploys a joining site's own MinIO and audit subscriber when the site declares them
---

At a joining site's core node, phase 13 now runs `minio-bootstrap.yml` when
the site's end-state model marks MinIO present (`minio_enabled`), and then
`audit-subscriber-deploy.yml` when it marks the audit subscriber present (its
pin, not declared absent), each limited to the node, after the health
publishers. Each credential the two plays read is required in phase 3, before
the node changes, and a missing one stops the run with GB-462, naming the
variable. One it cannot deploy (its play is not in the checkout, or the site's
leaf manifest carries no leaf for the subscriber) is refused at plan time
with GB-463. A site that declares neither is unchanged. (#725)

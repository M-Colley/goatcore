---
heading: For someone deploying
title: "Added: join-node builds a joining site's LAN DNS, docs and log shipper"
---

When the end-state model marks `lan-coredns`, `goat-docs` or `goat-logship`
present on a joining site's core node, `goatbuilder join-node` phase 13 now runs
its play there, after the site's own MinIO and audit subscriber, and no longer
names it "not built yet (gate row I3)". Each credential those plays read is
required in phase 3, before the node changes (GB-512): the release token when the
site declares a private docs release, the log shipper's S3 ingest pair when its
sink is `s3`. The LAN DNS play is now `ops/ansible/lan-coredns-deploy.yml`;
`site-services.yml` imports it where its play used to be, so a founder's
`standup` runs the same steps as before.

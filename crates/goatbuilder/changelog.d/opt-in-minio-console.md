---
heading: For someone deploying
title: "Added: the MinIO console is an opt-in component"
---

`goatbuilder deploy minio-console` runs `minio-console-deploy.yml` on a goatnet
that lists `minio-console` under `opt_in:`: it provisions the console's sign-in
client, then applies the minio role with it, at the MinIO image the pins hold.
The play leaves two kinds of host as they are, each with one line: a host at a
joining site, since the sign-in client is an identity write the founding site
makes, and a host that declares `minio_enabled: false`. MinIO holds data, so the
component is `restore-required`: an image re-pin restores no object.

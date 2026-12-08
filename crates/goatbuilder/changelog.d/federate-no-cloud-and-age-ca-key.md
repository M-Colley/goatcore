---
heading: For someone deploying
title: "Fixed: federate on a grown goatlite: no aws-vault, and an age-encrypted ca_key is read as one"
---

On a goatnet that declares `deploy.cloud: none` (or a goatlite on its LAN),
`goatbuilder federate` now runs every phase's plays and probes, and
`federate backout` its plays, with `GOAT_AWS_MODE=none`, as the other verbs
already did, so phase 1 no longer stops on aws-vault keyring errors. A
`GOAT_AWS_MODE` set in the shell still wins. The dry run lists it among the
inputs.

`secrets.federation.ca_key` naming an age-encrypted key (a `.age` name or an
age header, such as a goatlite's `<state_dir>/<goatnet>-ca/ca.key.age`) is now
read as the age-encrypted key, which phase 8 opens with
`goat_federation_ca_key_from_age: true`, instead of a plain key that phase 1
refused (GB-141). An age-encrypted key named through `FED_CA_KEY` or
`goat_federation_ca_key` is refused with the names to use instead.
(#2744)

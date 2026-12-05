---
heading: For someone deploying
title: "Fixed: secrets init no longer blanks the OWNER_EMAIL you export"
---

Since 0.14.0, `goatbuilder secrets init` wrote `OWNER_EMAIL=` and, without a single SSH
public key, `PLATFORM_ADMIN_SSH_PUBKEYS=` into the env file. Every run loads that file over
your environment, so a value you had exported was replaced by an empty one and standup
stopped in phase 1 with GB-060. Init now writes a value it does not have as a commented
line (`# OWNER_EMAIL=`), and writes no `OWNER_EMAIL` line when `deploy.owner` is declared.
A file written by 0.14.0 needs no change: an empty value in it no longer replaces one your
environment sets.

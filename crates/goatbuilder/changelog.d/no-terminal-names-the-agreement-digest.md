---
heading: For someone deploying
title: "Fixed: without a terminal, an agreement digest not yet compared is named with the command that compares it"
---

A run of phases 6 to 9 without a terminal and without `--agreement-digest`
compares nothing with the partner, and `deploy` used to refuse later with
GB-194 without naming the command. Phase 6 now names the digest and the
command that compares it (`goatbuilder federate <partner> --from 6 --to 6
--agreement-digest <digest> --yes`), and `deploy` without a terminal refuses
with GB-194 naming both, before it asks for the admission digest (GB-630).
GB-188's list of changed inputs no longer prints a URL's userinfo: a value
such as `DOCKER_HOST=ssh://user:password@host` is shown as
`ssh://<redacted>@host`. The same holds for `federate --dry-run`'s list of
inputs and phase commands (`-o json` and the tutor's log), and for
scheme-less forms: `user:pass@host:path`, `token@host:path`, and a DSN such
as `user:pass@tcp(host)/db` lose everything before the last `@`.
(#2769)

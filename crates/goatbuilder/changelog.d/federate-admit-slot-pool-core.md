---
heading: For someone deploying
title: Fixed: phase 10 admits and backs out on a slot-pool core without an org fragment
---

On a core router the goat-zenoh role runs with `zenoh_identity_model:
per-uuid-slot-pool` (every goatlite core), phase 10 of `goatbuilder
federate <partner>` stopped with GB-194: it fetched the org fragment at
`goat_zenoh_acl_org_path`, which the role creates only for per-vendor cores.
On such a core, with `FED_CORE_ACL_ORG` unset, admission now fetches, merges
and places no org fragment: the role renders the whole access control from
its declarations, and the partner's `zenoh_sovereign_peerings` entry carries
the admission. Every ansible call it makes runs through `with-aws` with
colour off and Ansible's output format pinned. Its dry runs and its
restart run only the role's `zenoh-admit` tasks (`--tags zenoh-admit`: the
read-only pre-flight checks, the router leaf and the render, with the
restart they notify), so an admission never delivers trust roots, the
compose file or an image. The router leaf must go where the role reads it
on the core machine, host_vars included (GB-236). The mode and the configuration path are read as the core
machine resolves them (`ansible-inventory --host`); when its variables
cannot be read, the run says so. The core group must hold one machine as
`ansible-inventory --list` counts them, and when that command fails,
admission stops (GB-236). Sovereign ids must be 2 to 16 of a-z, 0-9 and
'-', CNs only A-Z, a-z, 0-9, '.' and '-', and key expressions printable
ASCII without space, quote or backslash (GB-194).
Before approval it runs the role's play in check mode with that entry, with
Ansible's diff size limit raised, applies the diff of the configuration to
the live file, and compares the two sides as parsed entries. Refused
(GB-195): output with an escape sequence, a diff line with any other
control character but tab, a task reported changed other than the render,
the router leaf and the restart, each matched with its role; a
configuration holding a character the router could read otherwise (a
carriage return, U+2028, U+2029, other control or whitespace characters,
anything but printable ASCII in a string, also by an escape), a duplicate
key or rule, subject or policy id, a number outside JSON5's grammar, a rule or subject without an id, an unquoted
word that is not a JSON5 value, or nesting deeper than 64 levels.
The summary shows the whole diff, every entry the partner can reach (its
own rules, subjects, policies and stores, the rules its policies name,
subjects that name one of its CNs or no CN and what they link, and the
access-control settings) as the core will hold them, and every other
changed entry, counted, as applied by this restart; the agreement's
fragment follows, labelled as the agreed rules. The approval digest covers
the entries the partner can reach and the digest of the other changes:
other changes than the ones shown need another approval. A dry run whose
diff Ansible skipped, that names another file, that changes none of the
partner's entries while its entry changes, that changes lines but no parsed
value, that changes another sovereign's entries, that adds a subject
with no CN (it matches every certificate), or that changes a policy or rule
reached through one already live is refused (GB-195), as are
`FED_CORE_ACL_SEED` or `FED_CORE_ACL_OUT` (GB-194). The dry run after
placing must give the same approval digest, and the live configuration must
not change before the restart, or nothing restarts and the placed files are
put back (GB-195). The CA bundle the router loads at the restart is read
from the core and each certificate shown by fingerprint and subject; the
approval digest binds the fingerprints. A trust root that
`goat_zenoh_extra_ca_paths` names but the bundle does not hold yet is
refused until the core is deployed with its play (GB-195), and the bundle
must be the same just before the restart (GB-195, placed files put back)
and after it (GB-196). The render must name that bundle only (an
endpoint carrying its own root is refused), keep mTLS on, and listen on
and dial `tls/` and `quic/` endpoints only. The configuration, the TLS
folder and everything in it must not be symbolic links on the core host,
before approval and just before the restart (GB-195). Its module calls on the core pass their arguments as JSON, and an
inventory path it reads that is not in clean absolute form, or a value
holding a Jinja statement or comment, is refused (GB-236). The compose
file the restart uses is shown in the summary; it must be the role
template's tree: the same keys at every depth and list items, the values
the template writes, and each value it fills in its variable's form with
no quote or line break (so no entrypoint, configs, secrets, device
request, other healthcheck command, port on every interface or extra
label; no `$` even written as a YAML escape, YAML tags such as
`!!binary`, YAML anchors, aliases, merge keys or explicit keys, YAML
directives or NUL; no volume mode other than `ro` and no read-write
configuration or TLS mount, mount paths Compose would clean, two volumes
with one target, or a volume inside another's target), mount the
configuration and TLS folder admission reads, and its digest is bound and
checked like the bundle. An inventory that sets `goat_zenoh_admit_restart`,
or fleet pins that deploy the router with another play than
`zenoh-deploy.yml`, are refused (GB-236). A change to
`access_control.enabled` or `default_permission` is refused. The restart
always recreates the router, and the run checks the container is new and
running and the role's wait ended ok after its retries, and that nothing
outside the render, the leaf and the restart changed in that run (GB-196). An admission writes no
rollback-ledger row. After the restart the live configuration is read
again; when any entry is not the one the dry run after placing rendered
(the portal's slot and carry subjects that reach no sovereign aside), the
run says so (GB-196).
`goatbuilder federate backout <partner>` on such a core reads no
org fragment either: it takes the partner out of `zenoh_sovereign_peerings`,
runs the role's play with the paths the core machine resolves, and
converges only when the live configuration, read after the run, no longer
holds the partner's rules; a value in any entry the role would render raw
stops it, naming the file, the entry and the field. Per-vendor cores and
`FED_CORE_ACL_ORG` work as before. (#1921)

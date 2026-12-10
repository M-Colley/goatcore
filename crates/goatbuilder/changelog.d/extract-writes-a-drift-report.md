---
heading: For someone deploying
title: "Added: goatbuilder extract writes a signed drift report of the NetBird settings the configuration does not declare"
---

Beside each extract, `goatbuilder extract` now writes
`<site>-<UTC time>.drift.json`, signed the same way. It lists every NetBird
setting the site's store holds that the goatnet's configuration does not
declare: groups and policies missing from `netbird_acl_taxonomy.yml` and
`netbird_acl_matrix.yml`, nameserver groups that are no site's mesh resolver,
setup keys that put peers in undeclared groups, and every route, network,
posture check and DNS zone or record, which no playbook writes. Nothing applies
the report: a setting returns after a rebuild only through a reviewed change to
the configuration (ADR 1319 decision 5). A machine's membership of an
undeclared group is a line in the report and is no longer carried in the
extract.

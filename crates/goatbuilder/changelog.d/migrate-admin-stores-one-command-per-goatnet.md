---
heading: For someone deploying
title: Added: goatbuilder migrate admin-stores moves a goatnet's admin stores into one database, every site in one command
---

`goatbuilder migrate admin-stores <environment>` runs ADR 1296's move of the
portal registry and the ID console's stores into `goat_admin` on each site in
turn: `drive.sh` preflight and backup, stop the portal and the ID console,
`drive.sh` merge, the committed `admin_stores_shared_database: true`, their
deploys, their health. Before any site moves, every site's preflight runs,
including a check that the site host reaches its second host over SSH. It stops
at the first site that fails and prints that site's rollback; run it again and finished sites are skipped. It prints each
site's portal and console downtime, and `--drill` writes it into the drill
record. Every site declares `admin_stores_shared_database: true` and
`admin_stores_merge_offhost: HOST:DIR` in its group_vars first; `--dry-run`
shows every step and command and changes nothing (#2400).

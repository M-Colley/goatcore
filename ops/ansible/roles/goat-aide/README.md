# goat-aide

Part of the host security services: [host-security-services.md](../../../../docs/design/host-security-services.md). Run through `ops/ansible/host-security-services.yml`, one host per run. Tests: `tests/syntax-check.sh` (syntax check of the play, then `tests/render.yml`).

The daily check is the role's own `goat-aide-check.timer`, turned on by `tasks/init.yml` once the database exists. It writes its exit code to the node-exporter textfile collector (`goat_aide.prom`), and goat-obs `rules/host-integrity.yml` alerts when files changed, the check failed, or it stopped running. Ubuntu's `dailyaidecheck.timer` is turned off.

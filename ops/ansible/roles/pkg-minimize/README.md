# pkg-minimize

Purge the packages a host does not need; never purge one goat needs. Design and the full
contract: [`docs/design/host-package-removal.md`](../../../../docs/design/host-package-removal.md).

```
ansible-playbook -i <inventory> pkg-minimize.yml -e target=<host>          # simulate: changes nothing
ansible-playbook -i <inventory> pkg-minimize.yml -e target=<host> \
  -e pkg_minimize_phase=apply -e pkg_minimize_approved_sha256=<reviewed hash>
```

| Variable | Default | Meaning |
|---|---|---|
| `pkg_minimize_phase` | `simulate` | `simulate` or `apply` |
| `pkg_minimize_approved_sha256` | `""` | The reviewed simulation's hash for this host; apply refuses any other |
| `pkg_minimize_keep_always` | see defaults | Always kept |
| `pkg_minimize_keep_diagnostic` | see defaults | The everyday tools the runbooks use |
| `pkg_minimize_keep_role_installed` | `vars/role-installed.yml` | Generated: every package a goat role or playbook installs |
| `pkg_minimize_keep_extra` | `[]` | Host additions, each `{name, reason}` |
| `pkg_minimize_purge_groups` | see defaults | What is purged, by group |
| `pkg_minimize_report_dir` | `<repo>/.pkg-minimize` | Reports, on the controller |

After adding or changing a package in any role or playbook: `ops/ci/pkg-minimize-keep-list.py --write`.

Tests: `tests/syntax-check.sh` (plan unit tests, playbook syntax) and
`tests/container-apply.sh` (simulate, refuse, apply and re-simulate in an Ubuntu container).

# Guard bypass switches

Every environment sentinel that disarms a guard or preflight in this repository, in one place. A bypass that a script sets for you is a guard that has been removed without saying so, so each switch below is set by a person, per invocation where the guard allows it.

| Switch | Disarms | Scope | Set where |
|---|---|---|---|
| `GOAT_ALLOW_DESTRUCTIVE_GIT=1` | `.claude/hooks/pretooluse-destructive-git-guard.sh`: hard reset, force-push without lease, forced branch delete, `clean -f`, stash mutations, forced worktree removal | one command | in the command string |
| `GOAT_ALLOW_MASTER_GIT_MUTATE=1` | `.claude/hooks/pretooluse-master-worktree-git-guard.sh`: a mutating git op without `git -C <linked worktree>` | one command | in the command string; the preflight's stale-trunk refusal names it because a master fast-forward is exactly this case |
| `GOAT_ALLOW_DOCKER_DESKTOP=1` | `.claude/hooks/pretooluse-docker-desktop-guard.sh` | one command | in the command string |
| `GOAT_DOCKER_DESKTOP_OK=1` or `~/.goat/state/docker-desktop-allowed` | the same guard | session or machine | environment at launch, or the state file |
| `GOAT_ALLOW_MASTER_WRITE=1` | `.claude/hooks/pretooluse-master-worktree-write-guard.sh`: Edit/Write into the master worktree | session | environment at launch (tool calls carry no per-command env) |
| `GOAT_SKIP_ANSIBLE_PREFLIGHT=1` | `ops/scripts/ansible-preflight.sh` stale-trunk refusal | one run | environment |
| `GOAT_SKIP_ARG_GUARDS=1` | the preflight's zero-task `--tags` and mesh-inventory-collision guards | one run | environment |
| `GOAT_SKIP_GHCR_PARITY=1` | the preflight's registry-namespace parity call | one run | environment |
| `GOAT_ANSIBLE_TRUNK_REMOTE=<name>` | not a bypass: which remote the preflight treats as trunk (default `usareur-af`) | one run | environment |
| `GOAT_ANSIBLE_TRUNK_BRANCH=<name>` | not a bypass: which branch of the trunk remote the preflight and fresh-source judge a plain checkout against (default `main`); an assembled tree ignores it | one run | environment |
| `GOAT_CLOSEOUT_PROTOCOL=off` | the default-on close-out skill | session | environment |
| `--no-verify` | both halves of `ops/git-hooks/pre-commit`, including `ops/ci/check-no-live-secret.sh`, the only guard for shapeless live secrets | one commit | CONTRIBUTING forbids it |
| `work release --allow-unmerged "<reason>"` | the merge-check in `ops/work/work release`; the reason is recorded | one release | command line |
| `# docker-bridge-ip-ok: <reason>` as a trailing comment | `ops/ci/check-no-docker-bridge-ip-pins.sh` for that one line only; meant for a network's own ipam gateway, which is a definition rather than a pin; the reason is required and a bare marker is refused (PR #958) | one line | in the artifact, next to the address |

Not overridable by design: `.claude/hooks/pretooluse-agent-reference-guard.sh`.

To put one role's fix onto a goatnet, run the role through `ops/ansible/one-role.yml` instead of writing a play file into the tree and setting `GOAT_SKIP_ANSIBLE_PREFLIGHT=1`. The route needs no switch:

```bash
cd ops/ansible && ../scripts/ansible-preflight.sh -i inventory/<file> one-role.yml \
  -e goat_one_role=<role> -e goat_one_role_hosts=<group or host>
```

The route never runs from the checkout it is started in. `ansible-preflight.sh` copies the reviewed commit into a fresh folder under `~/.cache/goat/one-role` and runs from the copy:

- in a clone, the trunk's `main` (`<trunk remote>/main`, fetched first; on an islanded site, `GOAT_DEPLOY_OFFLINE=1`, the trunk the clone already has);
- in an assembled tree, the overlay's `main`, fetched the same way, and the tree that commit's own `assemble.sh` builds.

Git copies the commit with no system or global configuration, no fsmonitor and no hooks, so edits, untracked and ignored files, the index and git settings in the checkout change nothing. The commits copied are printed and recorded in the deploy ledger row (`source_tree`), and the folder is removed when the run ends. A fix reaches a goatnet this way once it has landed on the trunk, or on the overlay's main.

From the checkout, the route takes only:

- the inventory named with `-i`, which must be a file of the commit copied;
- the environment the copy names (below);
- what the checkout's local configuration declares about the secret store and the image namespace (`ops/goatbuilder/goatbuilder.yaml`, `goatlite.yaml`, read by the copy's `ops/secrets/posture.py`), and the secret references in the master worktree's `.envrc.local.d/*.refs`. Its `*.envrc` files are not sourced.

The copy's preflight and `ansible-playbook` start under `env -i` with only a fixed base (`PATH`, `HOME`, locale, terminal, `SSH_AUTH_SOCK`, proxies, `TMPDIR`, `TZ`), secret-store settings (`OP_*`, `BAO_*`, `VAULT_*`, `SOPS_*`, `BW_*`, `GOAT_SECRET_*`), any variable whose value is a secret reference, the `GOAT_*` names the copy's route scripts read, and the names the copy's Ansible files for the listed roles read (`lookup('env', …)`, a configured `*_envvar:` name, `os.environ` in a plugin).

Refused with GB-537 before anything is copied:

- any `LD_*`, `DYLD_*` or `GIT_*` variable;
- any variable that picks the trunk or the source, records another source, or turns a check off: `GOAT_SKIP_*`, `GOAT_LADDER_*`, `GOAT_DEPLOY_LADDER_SKIP`, `GOAT_ANSIBLE_TRUNK_REMOTE`, `GOAT_FRESH_SOURCE_TRUNK`, `GOAT_OVERLAY_*`, `GOAT_GOATSTUFF_DIR`, `GOAT_GOATRODEO_DIR`, `GOAT_ALLOW_MASTER_GIT_MUTATE`, `GOAT_DEPLOY_SOURCE_TREE`, `GOAT_PARITY_TTL_MIN` and `GOAT_ONE_ROLE_COPY`. The route has no switch;
- Ansible's config, inventory, roles, collections, module and plugin variables, any other `ANSIBLE_*` setting but the colour ones, and any `PYTHON*` setting but the output and bytecode ones;
- a run from anywhere but the checkout's `ops/ansible`.

In the copy, `ops/scripts/lib/one_role.py` then refuses with GB-537:

- a role not listed in `ops/ansible/one-role-roles.txt`, or an extra var its line does not list;
- extra vars in any form but `-e key=value` with plain values (no quotes, spaces, braces or backslashes);
- hosts that are `all`, `localhost`, a pattern, a range or an exclusion, or that are not plain group or host names in the named inventories reaching at least one host;
- an option outside a fixed set. The set leaves out anything that sets extra vars another way, skips part of the role, loads code from elsewhere or runs a program on the controller (`--tags`, `-M`, `-c`, the SSH argument options, a vault password file or id, and the like).

On the route, Ansible's module and plugin paths are pinned to the copy, facts are cached in memory only, and Python keeps bytecode in the run's own folder. Every other preflight check runs as for any play, the release ladder included.

The route trusts:

- the `ansible-preflight.sh` and `ops/scripts/lib/one_role.py` it is started with, which make the copy;
- the `git`, `env`, Python and Ansible on `PATH`, and the collections installed for them (`~/.ansible/collections`);
- the operator's SSH configuration and agent;
- `HOME`, and the git configuration in it for the copy's own git commands;
- for an assembled tree, the overlay checkout its marker names, and the `assemble.sh` of that checkout's main;
- on an offline run, the checkout's own trunk ref.

Known hardcoded uses, which the switch's own rule says should not exist: `ops/federation-partnerenv/drill/lib/tunnel.sh:80` and `fabric.sh:119` set `GOAT_SKIP_ANSIBLE_PREFLIGHT=1` for the drill's generated plays, so those runs never see the stale-tree check. Open item in the guard-cull review.

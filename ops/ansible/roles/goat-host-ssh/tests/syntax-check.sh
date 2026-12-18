#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run only the role inside the container. No host mounts or published ports.
set -euo pipefail
cd "$(dirname "$0")"
ANSIBLE_ROLES_PATH="$(cd ../.. && pwd)"
export ANSIBLE_ROLES_PATH ANSIBLE_PIPELINING=true
ansible-playbook -i 'localhost,' -c local ../../../host-security-services.yml -e target=localhost --syntax-check

container=
work=$(mktemp -d)
close_master() {
  if [[ -S $work/ctl ]]; then
    ssh -F /dev/null -S "$work/ctl" -O exit testadmin@ssh_fixture
  fi
}
cleanup() {
  close_master
  if [[ -n $container ]]; then docker rm -f "$container" >/dev/null; fi
  rm -f "$work/key" "$work/key.pub" "$work/known_hosts" "$work/inventory"
  rmdir "$work"
}
trap cleanup EXIT
ssh-keygen -q -t ecdsa -b 256 -N '' -f "$work/key"
inside() { docker exec -i "$container" "$@"; }
apply_role() {
  ansible-playbook -i "$work/inventory" play.yml -u testadmin --private-key "$work/key" \
    -e 'ansible_python_interpreter=/usr/bin/python3' "$@"
}
reject() {
  local output expected
  if output=$(apply_role 2>&1); then
    echo "$output" >&2
    echo "Expected failure containing $1" >&2
    exit 1
  fi
  # For rescued failures require the final report itself to contain each cause.
  output=${output##*report the rejected change]}
  for expected in "$@"; do
    if ! grep -Fq "$expected" <<<"$output"; then
      echo "$output" >&2
      echo "Missing failure detail: $expected" >&2
      exit 1
    fi
    echo "Rejected: $expected"
  done
}
fresh_login() {
  ssh -F /dev/null -i "$work/key" -o BatchMode=yes -o IdentitiesOnly=yes \
    -o "UserKnownHostsFile=$work/known_hosts" -o StrictHostKeyChecking=yes \
    -o "ProxyCommand=docker exec -i $container nc 127.0.0.1 22" testadmin@ssh_fixture \
    'printf "%s\n" "${GOAT_TEST_MARKER:-blocked}"'
}
marker() {
  fresh_login | grep -Fx "$1"
}

drop=/etc/ssh/sshd_config.d/00-goat-host.conf
receipt=/run/goat-host-ssh.reloaded
pending=/etc/ssh/.goat-host-ssh.pending
interrupt_install() {
  local encoded
  encoded=$(base64 < ../files/00-goat-host.conf | tr -d '\n')
  inside python3 - install "$encoded" < ../files/verify.py | grep -Fx pending
  inside stat -c '%u:%g:%a' "$pending" | grep -Fx 0:0:600
  inside stat -c '%u:%g:%a' "$drop" | grep -Fx "0:0:$1"
  inside cat "$drop" | diff -u ../files/00-goat-host.conf -
}
for release in 22.04 24.04 26.04; do
  base=$(awk -F'"' -v v="$release" 'index($2, "ubuntu:" v "@sha256:") == 1 {print $2}' ../../../../goatbuilder/bundle-ubuntu.yaml)
  [[ $base == ubuntu:*@sha256:* ]]
  image=$(docker build --build-arg "BASE=$base" -q - < Dockerfile)
  container=$(docker run -d --network none "$image" sleep infinity)
  inside bash -eu <<'SETUP'
echo "127.0.1.1 $(hostname)" >> /etc/hosts
ssh-keygen -A
install -d -m 700 -o testadmin -g testadmin /home/testadmin/.ssh
echo 'testadmin ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/testadmin
chmod 440 /etc/sudoers.d/testadmin
echo 'GOAT_TEST_MARKER=allowed' >/home/testadmin/.ssh/environment
echo 'PermitUserEnvironment yes' >/etc/ssh/sshd_config.d/90-fixture.conf
# No systemd in this fixture. Deliver the reload signal to the real daemon.
cat >/usr/local/bin/systemctl <<'SH'
#!/bin/sh
set -eu
[ "$*" = "reload ssh.service" ]
echo reload >> /run/reloads
if [ -f /run/refuse ]; then rm /run/refuse; echo refused-reload >&2; exit 1; fi
if [ -f /run/refuse-again ]; then rm /run/refuse-again; echo refused-rollback >&2; exit 1; fi
kill -HUP "$(cat /run/sshd.pid)"
if [ -f /run/edit-after-reload ]; then
  rm /run/edit-after-reload
  echo 'MaxAuthTries 4' > /etc/ssh/sshd_config.d/91-later.conf
fi
SH
chmod +x /usr/local/bin/systemctl
/usr/sbin/sshd
SETUP
  inside install -m 600 -o testadmin -g testadmin /dev/stdin /home/testadmin/.ssh/authorized_keys < "$work/key.pub"
  echo "ssh_fixture $(inside cat /etc/ssh/ssh_host_ecdsa_key.pub)" > "$work/known_hosts"
  # Route SSH over container stdin. Never expose a port or use the caller's SSH config.
  export ANSIBLE_SSH_ARGS="-F /dev/null -o IdentitiesOnly=yes -o UserKnownHostsFile=$work/known_hosts -o StrictHostKeyChecking=yes -o ControlMaster=auto -o ControlPersist=600s -o ControlPath=$work/ctl"
  export ANSIBLE_SSH_EXTRA_ARGS="-S $work/ctl -o 'ProxyCommand=docker exec -i $container nc 127.0.0.1 22'"
  echo 'ssh_fixture' > "$work/inventory"
  marker allowed
  # Extra variables outrank the probe's socket options. Reject them before a write.
  override=$(python3 -c 'import json, os; print(json.dumps({"ansible_ssh_extra_args": os.environ["ANSIBLE_SSH_EXTRA_ARGS"]}))')
  if output=$(apply_role -e "$override" 2>&1) || ! grep -Fq 'Set ansible_ssh_extra_args in inventory' <<<"$output"; then
    echo "$output" >&2
    echo 'Expected an unsafe SSH argument override to fail' >&2
    exit 1
  fi
  echo 'Rejected: extra variable override'
  # Exercise both inventory and controller configuration as the only route to SSH.
  if [[ $release == 24.04 ]]; then
    printf '\n[all:vars]\nansible_ssh_extra_args=%s\n' "$ANSIBLE_SSH_EXTRA_ARGS" >> "$work/inventory"
    unset ANSIBLE_SSH_EXTRA_ARGS
  fi
  apply_role --check --diff
  inside test ! -e "$drop"
  inside test ! -e "$pending"
  inside test ! -e "$receipt"
  inside test ! -e /run/reloads

  inside ln -s /etc/ssh/sshd_config "$drop"
  reject 'Unsafe SSH drop-in'
  inside test -L "$drop"
  inside unlink "$drop"
  echo 'AllowTcpForwarding no' | inside tee "$drop" >/dev/null
  reject 'Unrelated SSH setting'
  inside grep -Fx 'AllowTcpForwarding no' "$drop"
  inside unlink "$drop"

  inside ln -s /etc/ssh/sshd_config "$pending"
  reject 'Unsafe SSH rollback record'
  inside test -L "$pending"
  inside unlink "$pending"

  # A conflicting setting before Include wins. Undo a first install.
  inside sed -i '1iX11Forwarding yes' /etc/ssh/sshd_config
  reject 'Expected x11forwarding no'
  inside test ! -e "$drop"
  inside test ! -e /run/reloads
  inside sed -i '1d' /etc/ssh/sshd_config

  # Stop a first install after copying. A failed retry must undo that write.
  interrupt_install 644
  # A second link to the record under any other name stays refused.
  inside ln "$pending" /etc/ssh/other
  reject 'Unsafe SSH rollback record'
  inside unlink /etc/ssh/other
  # Publication can stop before it removes its temporary name. Check mode
  # leaves that name; the retry removes it.
  inside ln "$pending" "$pending.x"
  apply_role --check --diff
  inside test -e "$pending.x"
  inside sed -i '1iX11Forwarding yes' /etc/ssh/sshd_config
  reject 'Expected x11forwarding no'
  inside test ! -e "$drop"
  inside test ! -e "$pending"
  inside test ! -e "$pending.x"
  inside test ! -e "$receipt"
  inside test ! -e /run/reloads
  inside sed -i '1d' /etc/ssh/sshd_config

  # A Match override can leave global output looking correct.
  echo '# prior' | inside tee "$drop" >/dev/null
  inside chmod 0600 "$drop"
  inside cp /etc/ssh/sshd_config /run/original
  inside sh -c 'printf "\nMatch User testadmin Address 127.0.0.1\n    PermitEmptyPasswords yes\n" >> /etc/ssh/sshd_config'
  reject 'Expected permitemptypasswords no for operator'
  inside grep -Fx '# prior' "$drop"
  inside test ! -e /run/reloads
  inside cp /run/original /etc/ssh/sshd_config

  # A retry that finds the desired bytes still owns the original file.
  interrupt_install 600
  inside touch /run/refuse
  reject 'refused-reload'
  inside test ! -e "$pending"
  inside grep -Fx '# prior' "$drop"
  inside stat -c %a "$drop" | grep -Fx 600
  inside cat /run/reloads | wc -l | grep -Ex ' *2'
  inside test ! -e "$receipt"
  marker allowed

  # A second failure must report both causes after restoring the old file.
  inside touch /run/refuse /run/refuse-again
  reject 'refused-reload' 'refused-rollback' 'Keep the current SSH session open'
  inside grep -Fx '# prior' "$drop"
  inside test ! -e "$receipt"

  # This valid, unloaded restriction leaves the existing SSH session usable.
  # A probe reusing that session would let the role record a false success.
  other=/etc/ssh/sshd_config.d/90-other.conf
  echo 'AllowUsers someoneelse' | inside tee "$other" >/dev/null
  inside /usr/sbin/sshd -t
  marker allowed
  reject 'Fresh SSH login failed' 'Keep the current SSH session open'
  ssh -F /dev/null -S "$work/ctl" -O check testadmin@ssh_fixture
  inside grep -Fx '# prior' "$drop"
  inside test ! -e "$receipt"
  inside cat /run/reloads | wc -l | grep -Ex ' *6'
  if output=$(fresh_login 2>&1) || ! grep -Fq 'Permission denied' <<<"$output"; then
    echo 'Expected the other drop-in to refuse new logins' >&2
    exit 1
  fi
  inside unlink "$other"
  inside systemctl reload ssh.service
  marker allowed

  apply_role
  inside stat -c '%u:%g:%a' "$receipt" | grep -Fx 0:0:600
  inside cat "$drop" | diff -u ../files/00-goat-host.conf -
  inside sshd -T -C user=testadmin,addr=127.0.0.1,host=127.0.0.1 |
    grep -Ex '(x11forwarding|permituserenvironment|permitemptypasswords) no' |
    sort | diff -u <(tr '[:upper:]' '[:lower:]' < ../files/00-goat-host.conf | sort) -
  marker blocked
  apply_role | grep 'changed=0 .*failed=0'
  inside cat /run/reloads | wc -l | grep -Ex ' *8'

  # Interrupt a replacement after writing the right bytes but before reload.
  # A receipt from the preceding installation must not suppress the reload.
  inside unlink "$drop"
  inside systemctl reload ssh.service
  marker allowed
  inside tee "$drop" < ../files/00-goat-host.conf >/dev/null
  inside chmod 0600 "$drop"
  apply_role
  marker blocked
  inside cat /run/reloads | wc -l | grep -Ex ' *10'
  inside unlink "$receipt"
  apply_role
  inside cat /run/reloads | wc -l | grep -Ex ' *11'

  # A separate reload can leave a temporary override active after its removal.
  earlier=/etc/ssh/sshd_config.d/00-before.conf
  echo 'PermitUserEnvironment yes' | inside tee "$earlier" >/dev/null
  inside systemctl reload ssh.service
  marker allowed
  inside unlink "$earlier"
  apply_role
  marker blocked
  inside cat /run/reloads | wc -l | grep -Ex ' *13'
  apply_role | grep 'changed=0 .*failed=0'
  # A write during reload must never advance the receipt to that later version.
  inside cp "$receipt" /run/last-receipt
  inside touch /etc/ssh/sshd_config /run/edit-after-reload
  reject 'SSH configuration changed during reload'
  inside cmp "$receipt" /run/last-receipt
  apply_role
  inside cat /run/reloads | wc -l | grep -Ex ' *15'
  inside test ! -e "$pending"
  apply_role | grep 'changed=0 .*failed=0'

  inside sed -i '1iPermitUserEnvironment yes' /etc/ssh/sshd_config
  reject 'Expected permituserenvironment no'
  inside cat "$drop" | diff -u ../files/00-goat-host.conf -
  close_master
  echo "PASS: $base"
  docker rm -f "$container" >/dev/null
  container=
done

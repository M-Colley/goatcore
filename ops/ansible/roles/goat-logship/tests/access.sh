#!/usr/bin/env bash
# GHSA-x44g: the collector's read access is by group, never root. Runs
# tasks/access.yml on localhost as the invoking user against scratch files
# (journal dir, audit log, auditd.conf, Docker socket); never the host's.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0
fail() { echo "  FAIL $1"; fails=$((fails + 1)); }
play() { ansible-playbook -i localhost, --connection local "$SCRIPT_DIR/access.yml" "$@" 2>&1; }
report() { printf '%s\n' "$1" | sed -n 's/.*"ACCESS=\(.*\)"$/\1/p' | head -1 | tr -d '\\'; }

# A group the invoker belongs to other than their primary one stands in for
# systemd-journal / adm / docker, so regrouping is possible without root.
me="$(id -un)"; my_gid="$(id -g)"
tg="$(id -G | tr ' ' '\n' | grep -vx "$my_gid" | grep -vx 0 | head -1 || true)"
[ -n "$tg" ] || { echo "[goat-logship/access] SKIP (invoker has no supplementary group)"; exit 0; }
tgn="$(getent group "$tg" | cut -d: -f1)"

mkdir -p "$work/journal" "$work/audit"
chgrp "$tg" "$work/journal"; chmod 2755 "$work/journal"
: > "$work/audit/audit.log"; chmod 0600 "$work/audit/audit.log"; chmod 0700 "$work/audit"
printf 'log_file = %s\nlog_group = root\n' "$work/audit/audit.log" > "$work/auditd.conf"
: > "$work/docker.sock"; chgrp "$tg" "$work/docker.sock"
base=(-e logship_user="$me" -e '{"logship_create_user": false, "logship_auditd_reload": false}'
      -e "{\"logship_journal_dirs\": [\"$work/journal\"]}"
      -e logship_auditd_log_path="$work/audit/audit.log" -e logship_auditd_conf_path="$work/auditd.conf"
      -e logship_docker_socket="$work/docker.sock" -e logship_docker_proxy_user=nobody)

# 1. Audit log root-only (0600, dir 0700): managed, it is regrouped, and the
#    collector gets that group, not root.
if out="$(play "${base[@]}" -e logship_auditd_log_group="$tgn")"; then
  r="$(report "$out")"
  [ "$(stat -c '%g %a' "$work/audit/audit.log")" = "$tg 640" ] && [ "$(stat -c '%g %a' "$work/audit")" = "$tg 750" ] \
    && echo "  ok   audit log and its dir regrouped to $tgn (0640 / 0750)" || fail "audit log: $(stat -c '%g %a' "$work/audit/audit.log") dir $(stat -c '%g %a' "$work/audit")"
  grep -qx "log_group = $tgn" "$work/auditd.conf" && ! grep -qx 'log_group = root' "$work/auditd.conf" \
    && echo "  ok   auditd.conf log_group set to $tgn" || fail "auditd.conf: $(grep log_group "$work/auditd.conf")"
  [ "$r" = "{\"uid\": \"$(id -u)\", \"gids\": [\"$tg\"], \"docker_gid\": \"$tg\"}" ] \
    && echo "  ok   collector groups are the paths' groups ($r)" || fail "groups: $r"
else fail "managed audit log: play failed"; printf '%s\n' "$out" | tail -6; fi

# 2. Audit log root-only and not managed: the play stops, naming the path.
chmod 0600 "$work/audit/audit.log"; chgrp "$my_gid" "$work/audit/audit.log"
if out="$(play "${base[@]}" -e '{"logship_auditd_manage_log_group": false}')"; then fail "unreadable audit log: play passed"
elif printf '%s\n' "$out" | grep -q "cannot read $work/audit/audit.log"; then echo "  ok   an owner-only log stops the play"
else fail "unreadable audit log: failed for another reason"; printf '%s\n' "$out" | tail -6; fi

# 3. A path readable only through group root does not count.
if [ "$(id -u)" != 0 ]; then
  if out="$(play "${base[@]}" -e logship_user=root)"; then fail "logship_user root: play passed"
  elif printf '%s\n' "$out" | grep -q "must not run as root"; then echo "  ok   a uid-0 collector user stops the play"
  else fail "root user: failed for another reason"; printf '%s\n' "$out" | tail -6; fi
fi

# 3b. The proxy may not share the collector's uid (it would own the socket dir).
chmod 0640 "$work/audit/audit.log"; chgrp "$tg" "$work/audit/audit.log"
if out="$(play "${base[@]}" -e logship_docker_proxy_user="$me")"; then fail "proxy user = collector user: play passed"
elif printf '%s\n' "$out" | grep -q "must have its own non-root uid"; then echo "  ok   a proxy user equal to the collector's stops the play"
else fail "proxy user: failed for another reason"; printf '%s\n' "$out" | tail -6; fi

# 4. No container-stdout source: the Docker socket is not looked at.
rm -f "$work/docker.sock"; chmod 0640 "$work/audit/audit.log"; chgrp "$tg" "$work/audit/audit.log"
if out="$(play "${base[@]}" -e '{"logship_docker_sources_enabled": false}')"; then
  r="$(report "$out")"; [ "$r" = "{\"uid\": \"$(id -u)\", \"gids\": [\"$tg\"], \"docker_gid\": \"\"}" ] \
    && echo "  ok   no Docker socket needed without container-stdout sources" || fail "no docker: $r"
else fail "no docker sources: play failed"; printf '%s\n' "$out" | tail -6; fi

# 5. An empty directory where the audit log goes (left by a file bind of a
#    log that did not exist yet): removed, and the play goes on.
nod=(-e '{"logship_docker_sources_enabled": false}')
rm -f "$work/audit/audit.log"; mkdir "$work/audit/audit.log"; chmod 0750 "$work/audit"; chgrp "$tg" "$work/audit"
if out="$(play "${base[@]}" "${nod[@]}" -e logship_auditd_log_group="$tgn")"; then
  [ ! -e "$work/audit/audit.log" ] && echo "  ok   an empty directory at the audit log path is removed" || fail "empty dir: still there"
else fail "empty dir at audit log: play failed"; printf '%s\n' "$out" | tail -6; fi

# 6. The same directory with content: the play stops, naming the path.
mkdir -p "$work/audit/audit.log"; : > "$work/audit/audit.log/kept"
if out="$(play "${base[@]}" "${nod[@]}" -e logship_auditd_log_group="$tgn")"; then fail "dir with content: play passed"
elif printf '%s\n' "$out" | grep -q "$work/audit/audit.log is a directory holding 1 entries"; then
  [ -e "$work/audit/audit.log/kept" ] && echo "  ok   a directory with content stops the play and is left as it is" || fail "dir with content: content gone"
else fail "dir with content: failed for another reason"; printf '%s\n' "$out" | tail -6; fi
rm -rf "$work/audit/audit.log"

# 7. The audit log is a symlink to a file outside its directory: the
#    collector mounts only the directory, so the play stops.
: > "$work/elsewhere.log"; chgrp "$tg" "$work/elsewhere.log"; chmod 0640 "$work/elsewhere.log"
ln -s "$work/elsewhere.log" "$work/audit/audit.log"
if out="$(play "${base[@]}" "${nod[@]}" -e '{"logship_auditd_manage_log_group": false}')"; then fail "symlink outside: play passed"
elif printf '%s\n' "$out" | grep -q "is a symlink to $work/elsewhere.log"; then echo "  ok   a symlinked log pointing outside its directory stops the play"
else fail "symlink outside: failed for another reason"; printf '%s\n' "$out" | tail -6; fi

# 8-11. auditd recovery after the path is repaired. Stub pgrep, auditctl and
#    systemctl on PATH stand in for auditd (never the host's): they log each
#    call, and "resume" or "start" writes the log as auditd would.
stub="$work/bin"; mkdir -p "$stub"; calls="$work/calls"
cat > "$stub/pgrep" <<'S'
#!/usr/bin/env bash
exit "${STUB_PGREP_RC:-0}"
S
cat > "$stub/auditctl" <<'S'
#!/usr/bin/env bash
echo "auditctl $*" >> "$STUB_CALLS"; [ -n "${STUB_NOLOG:-}" ] && exit 0
# STUB_HELD: auditd still holds a moved log, so resume opens nothing; rotate does.
[ -n "${STUB_HELD:-}" ] && [ "$2" = resume ] && exit 0
: > "$STUB_LOG"
S
cat > "$stub/systemctl" <<'S'
#!/usr/bin/env bash
case "$1" in
  cat) exit 0 ;;
  start) echo "systemctl $*" >> "$STUB_CALLS"; [ -n "${STUB_NOLOG:-}" ] || : > "$STUB_LOG" ;;
  is-active) echo active ;;
esac
S
chmod +x "$stub"/*
rec=(-e '{"logship_auditd_reload": true, "logship_auditd_recover_timeout": 2}' -e logship_auditd_log_group="$tgn")
recover() {  # recover <pgrep rc> [nolog]: an empty directory at the log path, then the play
  rm -rf "$work/audit/audit.log" "$calls"; mkdir "$work/audit/audit.log"
  STUB_PGREP_RC=$1 STUB_NOLOG=${2:-} STUB_CALLS="$calls" STUB_LOG="$work/audit/audit.log" PATH="$stub:$PATH" \
    play "${base[@]}" "${nod[@]}" "${rec[@]}"
}
if out="$(recover 0)"; then
  grep -qx "auditctl --signal resume" "$calls" && ! grep -q "systemctl start" "$calls" && [ -f "$work/audit/audit.log" ] \
    && echo "  ok   a running auditd is resumed (SIGUSR2) and its log is a file" || fail "running auditd: calls $(tr '\n' ';' < "$calls" 2>/dev/null)"
else fail "running auditd: play failed"; printf '%s\n' "$out" | tail -6; fi
if out="$(recover 1)"; then
  grep -qx "systemctl start auditd.service" "$calls" && ! grep -q "auditctl" "$calls" && [ -f "$work/audit/audit.log" ] \
    && echo "  ok   a stopped auditd is started and its log is a file" || fail "stopped auditd: calls $(tr '\n' ';' < "$calls" 2>/dev/null)"
else fail "stopped auditd: play failed"; printf '%s\n' "$out" | tail -6; fi
if out="$(recover 0 1)"; then fail "auditd writes no log: play passed"
elif printf '%s\n' "$out" | grep -q "auditd did not come back to writing"; then echo "  ok   an auditd that does not write its log again stops the play"
else fail "auditd writes no log: failed for another reason"; printf '%s\n' "$out" | tail -6; fi
# 11. The operator removed the directory: the log is absent, auditd is resumed.
rm -rf "$work/audit/audit.log" "$calls"
if out="$(STUB_PGREP_RC=0 STUB_CALLS="$calls" STUB_LOG="$work/audit/audit.log" PATH="$stub:$PATH" play "${base[@]}" "${nod[@]}" "${rec[@]}")"; then
  grep -qx "auditctl --signal resume" "$calls" && [ -f "$work/audit/audit.log" ] \
    && echo "  ok   an absent log (directory removed by hand) also resumes auditd" || fail "absent log: calls $(tr '\n' ';' < "$calls" 2>/dev/null)"
else fail "absent log: play failed"; printf '%s\n' "$out" | tail -6; fi

# 11b. A running auditd that still holds a moved log: resume opens nothing,
#     the rotation that follows opens a new log at its path.
rm -rf "$work/audit/audit.log" "$calls"
if out="$(STUB_PGREP_RC=0 STUB_HELD=1 STUB_CALLS="$calls" STUB_LOG="$work/audit/audit.log" PATH="$stub:$PATH" play "${base[@]}" "${nod[@]}" "${rec[@]}")"; then
  [ "$(tr '\n' ';' < "$calls")" = "auditctl --signal resume;auditctl --signal rotate;" ] && [ -f "$work/audit/audit.log" ] \
    && echo "  ok   a running auditd holding a moved log is resumed, then rotated to a new log" || fail "held log: calls $(tr '\n' ';' < "$calls" 2>/dev/null)"
else fail "held log: play failed"; printf '%s\n' "$out" | tail -6; fi

# 11c. auditd holds a moved log and does not rotate (num_logs below 2): resume
#     and rotate open nothing, and the play stops naming the auditd settings.
rm -rf "$work/audit/audit.log" "$calls"
if out="$(STUB_PGREP_RC=0 STUB_NOLOG=1 STUB_CALLS="$calls" STUB_LOG="$work/audit/audit.log" PATH="$stub:$PATH" play "${base[@]}" "${nod[@]}" "${rec[@]}")"; then fail "no rotation: play passed"
elif printf '%s\n' "$out" | tr -s ' \n' ' ' | grep -q "num_logs 2 or more or max_log_file_action keep_logs"; then echo "  ok   an auditd that does not rotate stops the play naming num_logs and max_log_file_action"
else fail "no rotation: failed for another reason"; printf '%s\n' "$out" | tail -6; fi

# 11d. Check mode with the log absent: no recovery, no signal, the play passes.
rm -rf "$work/audit/audit.log" "$calls"
if out="$(STUB_PGREP_RC=0 STUB_CALLS="$calls" STUB_LOG="$work/audit/audit.log" PATH="$stub:$PATH" play "${base[@]}" "${nod[@]}" "${rec[@]}" --check)"; then
  [ ! -s "$calls" ] && echo "  ok   check mode with an absent log sends no signal and passes" || fail "check mode: calls $(tr '\n' ';' < "$calls")"
else fail "check mode: play failed"; printf '%s\n' "$out" | tail -8; fi
: > "$work/audit/audit.log"

# 12. A symlink inside the directory is regrouped through its target.
rm -rf "$work/audit/audit.log"; : > "$work/audit/real.log"; chmod 0600 "$work/audit/real.log"; chgrp "$my_gid" "$work/audit/real.log"
ln -s "$work/audit/real.log" "$work/audit/audit.log"
if out="$(play "${base[@]}" "${nod[@]}" -e logship_auditd_log_group="$tgn")"; then
  [ "$(stat -c '%g %a' "$work/audit/real.log")" = "$tg 640" ] && echo "  ok   a symlinked log inside its directory is regrouped through its target" \
    || fail "symlink inside: target $(stat -c '%g %a' "$work/audit/real.log")"
else fail "symlink inside: play failed"; printf '%s\n' "$out" | tail -6; fi
rm -f "$work/audit/audit.log"; mv "$work/audit/real.log" "$work/audit/audit.log"

# 13. A file source directly in /var/log would mount all of it: refused.
if out="$(play "${base[@]}" "${nod[@]}" -e '{"logship_source_egress": true, "logship_egress_log_path": "/var/log/goat-egress-x.log"}')"; then fail "log in /var/log: play passed"
elif printf '%s\n' "$out" | grep -q "sits directly in /var/log"; then echo "  ok   a file source directly in /var/log stops the play"
else fail "log in /var/log: failed for another reason"; printf '%s\n' "$out" | tail -6; fi

# 14. A path not in normal form would hide /var/log from the check: refused.
for p in /var/log/./goat-egress-x.log /var/log/goat/../goat-egress-x.log /var/log//goat-egress-x.log; do
  if out="$(play "${base[@]}" "${nod[@]}" -e "{\"logship_source_egress\": true, \"logship_egress_log_path\": \"$p\"}")"; then fail "$p: play passed"
  elif printf '%s\n' "$out" | grep -q "is not an absolute path in normal form"; then echo "  ok   $p stops the play"
  else fail "$p: failed for another reason"; printf '%s\n' "$out" | tail -6; fi
done

[ "$fails" -eq 0 ] || { echo "goat-logship: access FAILED ($fails)"; exit 1; }
echo "goat-logship: access OK"

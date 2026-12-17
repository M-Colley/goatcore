#!/usr/bin/env bash
# port-free.sh: can a listener bind TCP port <port> at <address>?
#
# The hermetic registry is published on loopback only (docker run -p 127.0.0.1:443:443):
# the runner reaches it as ghcr.io through /etc/hosts -> 127.0.0.1, and the host
# containers reach it on the e2e-net network by its own address. So the listeners that
# stop it are the ones on that address and the wildcard ones (0.0.0.0, and a dual-stack
# [::] that ss prints as *). A listener on another address, such as 127.0.0.2:443 that
# some GitHub-hosted runners carry, or an IPv6-only [::]:443, leaves it free.
# Without <address>, a listener on any address counts. ss reads the kernel's socket
# table for every address at once.
#
# usage: ops/e2e/port-free.sh <port> [<ipv4 address>]
#   exit 0, no output      nothing that would conflict listens on <port>
#   exit 1                 something does: each conflicting listener is printed, with
#                          its process when sudo -n can read it
#   exit 2                 bad usage, or ss is missing (install iproute2)
set -uo pipefail
port="${1:-}" addr="${2:-}"
case "$port" in
  '' | *[!0-9]*) echo "usage: port-free.sh <port> [<ipv4 address>]" >&2; exit 2 ;;
esac
case "$addr" in
  '') ;;
  *[!0-9.]* | .* | *. | *..*) echo "usage: port-free.sh <port> [<ipv4 address>]" >&2; exit 2 ;;
esac
command -v ss >/dev/null 2>&1 || { echo "port-free.sh: ss is missing (install iproute2)" >&2; exit 2; }
# The owning process is visible only to root (or the owner); fall back to the
# listeners without it.
listeners="$(sudo -n ss -Htlnp "sport = :$port" 2>/dev/null)" \
  || listeners="$(ss -Htln "sport = :$port")" \
  || { echo "port-free.sh: ss could not read the socket table" >&2; exit 2; }
# Column 4 is the local address:port. An interface suffix (127.0.0.1%lo) is dropped.
held="$(printf '%s\n' "$listeners" | awk -v a="$addr" -v p=":$port" '
  NF < 4 { next }
  {
    local_ = $4
    host = substr(local_, 1, length(local_) - length(p))
    sub(/%.*/, "", host)
    if (a == "" || host == a || host == "0.0.0.0" || host == "*" || host == "[::ffff:" a "]" || host == "[::ffff:0.0.0.0]")
      print
  }')"
[ -z "$held" ] && exit 0
echo "port $port is in use${addr:+ at $addr}:"
printf '%s\n' "$held" | tr -s ' ' | sed 's/^/  /'
exit 1

#!/usr/bin/env bash
# port-free.sh: is nothing listening on TCP port <port>, at any address?
#
# The hermetic registry is published with `docker run -p 443:443`, which binds
# 0.0.0.0:443 (and [::]:443). A listener on any address, loopback, a single
# interface or IPv6, makes that docker run fail with "address already in use",
# so a probe of 127.0.0.1 alone is not enough. ss reads the kernel's socket
# table for every address at once.
#
# usage: ops/e2e/port-free.sh <port>
#   exit 0, no output      nothing listens on <port>
#   exit 1                 something does: each listener is printed, with its
#                          process when sudo -n can read it
#   exit 2                 bad usage, or ss is missing (install iproute2)
set -uo pipefail
port="${1:-}"
case "$port" in
  '' | *[!0-9]*) echo "usage: port-free.sh <port>" >&2; exit 2 ;;
esac
command -v ss >/dev/null 2>&1 || { echo "port-free.sh: ss is missing (install iproute2)" >&2; exit 2; }
listeners="$(ss -Htln "sport = :$port")" || { echo "port-free.sh: ss could not read the socket table" >&2; exit 2; }
[ -z "$listeners" ] && exit 0
# The owning process is visible only to root (or the owner); fall back to the
# listeners without it.
owners="$(sudo -n ss -Htlnp "sport = :$port" 2>/dev/null)" || owners=""
echo "port $port is in use:"
printf '%s\n' "${owners:-$listeners}" | tr -s ' ' | sed 's/^/  /'
exit 1

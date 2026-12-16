#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# goat-mitigate-nft — the firewall-close switch of ADR 1340
# (docs/design/rapid-vulnerability-response.md section 2).
#
#   goat-mitigate-nft throw <component> <port/proto>...   drop every packet to those ports
#   goat-mitigate-nft lift <component>                    delete that component's rules
#   goat-mitigate-nft list [component]                    print "<component> <port/proto>" lines
#
# The rules live in a table of their own, inet goat_mitigate, whose chain hooks prerouting
# at priority raw: ahead of Docker's DNAT, so a port a container publishes is closed as well
# as a host listener. A rule drops every packet to its port that arrives on any interface
# but loopback, Docker's bridges included, whatever its connection state, so open sessions
# are cut as well as new ones refused; a container reaches a thrown port no more than a
# peer outside does. Each rule carries the comment
# goat_mitigate:<component>. Lifting the last component's rules deletes the table.
#
# throw and lift print "changed" or "unchanged" as their last line. Bad arguments exit 2
# before nft is called.
set -euo pipefail

FAMILY=inet
TABLE=goat_mitigate
CHAIN=prerouting
NFT="${GOAT_MITIGATE_NFT_BIN:-nft}"

die() { printf 'goat-mitigate-nft: %s\n' "$*" >&2; exit 2; }

component_ok() {
  [[ "$1" =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] ||
    die "component '$1': lowercase letters, digits and hyphens, as in ops/pins/fleet-pins.yaml"
}

port_ok() {
  [[ "$1" =~ ^([0-9]{1,5})/(tcp|udp)$ ]] || die "port '$1': write it as <number>/tcp or <number>/udp"
  local n="${BASH_REMATCH[1]}"
  if [ "$n" -lt 1 ] || [ "$n" -gt 65535 ]; then die "port '$1': the number must be 1 to 65535"; fi
}

tag() { printf 'goat_mitigate:%s' "$1"; }

table_exists() { "$NFT" list table "$FAMILY" "$TABLE" >/dev/null 2>&1; }

# The chain's rules, one per line, with "# handle N" at the end (empty when no table).
rules() {
  if table_exists; then
    "$NFT" -a list chain "$FAMILY" "$TABLE" "$CHAIN" | grep 'comment "goat_mitigate:' || true
  fi
}

# Handles of one component's rules.
handles() { rules | grep -F "comment \"$(tag "$1")\"" | awk '{print $NF}' || true; }

# "<proto> dport <n>" of one component's rules, sorted.
ports_of() {
  rules | grep -F "comment \"$(tag "$1")\"" | grep -oE '(tcp|udp) dport [0-9]+' | sort || true
}

throw() {
  local c="$1"; shift
  component_ok "$c"
  [ "$#" -ge 1 ] || die "throw $c: name at least one port, as <number>/tcp"
  local p want=() script
  for p in "$@"; do port_ok "$p"; want+=("${p#*/} dport ${p%/*}"); done
  if [ "$(printf '%s\n' "${want[@]}" | sort -u)" = "$(ports_of "$c")" ]; then
    echo unchanged; return 0
  fi
  # One transaction: create the table and chain if absent, drop this component's old
  # rules, add its new ones.
  script="table $FAMILY $TABLE {
  chain $CHAIN {
    type filter hook prerouting priority raw; policy accept;
  }
}
"
  local h
  for h in $(handles "$c"); do script+="delete rule $FAMILY $TABLE $CHAIN handle $h
"; done
  for p in $(printf '%s\n' "$@" | sort -u); do
    script+="add rule $FAMILY $TABLE $CHAIN iifname != \"lo\" ${p#*/} dport ${p%/*} drop comment \"$(tag "$c")\"
"
  done
  printf '%s' "$script" | "$NFT" -f -
  echo changed
}

lift() {
  local c="${1:-}"
  [ -n "$c" ] || die "lift: name the component"
  [ "$#" -eq 1 ] || die "lift $c: takes the component only"
  component_ok "$c"
  local hs script="" h
  hs="$(handles "$c")"
  if [ -z "$hs" ]; then echo unchanged; return 0; fi
  for h in $hs; do script+="delete rule $FAMILY $TABLE $CHAIN handle $h
"; done
  printf '%s' "$script" | "$NFT" -f -
  [ -n "$(rules)" ] || "$NFT" delete table "$FAMILY" "$TABLE"
  echo changed
}

list() {
  local line c p
  rules | while IFS= read -r line; do
    c="$(printf '%s' "$line" | grep -oE 'comment "goat_mitigate:[a-z0-9-]+"' | sed -E 's/.*:([a-z0-9-]+)"/\1/')"
    p="$(printf '%s' "$line" | grep -oE '(tcp|udp) dport [0-9]+' | awk '{print $3 "/" $1}')"
    if [ -z "${1:-}" ] || [ "$c" = "$1" ]; then printf '%s %s\n' "$c" "$p"; fi
  done
}

cmd="${1:-}"; [ "$#" -gt 0 ] && shift
case "$cmd" in
  throw) [ "$#" -ge 1 ] || die "throw: name the component and its ports"; throw "$@" ;;
  lift) lift "$@" ;;
  list) [ "$#" -le 1 ] || die "list: at most one component"; [ -z "${1:-}" ] || component_ok "$1"; list "$@" ;;
  *) die "usage: goat-mitigate-nft throw <component> <port/proto>... | lift <component> | list [component]" ;;
esac

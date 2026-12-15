#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# frontdoor-networks-resubnet.sh — give each per-service network the host holds
# the subnet ops/ci/frontdoor-networks.yaml gives it, without stopping anything.
#
# Compose recreates a network whose subnet differs from its compose file only
# when no other container is attached; with the front door or a sidecar on it,
# `docker compose up` fails ("has active endpoints") and leaves the service it
# stopped down. So before any compose up, each such network is recreated in
# place: its labels and members (running or stopped) with their aliases are
# written to a record first, then the members are disconnected, the network is
# removed and created again at the list's subnet with the same labels, and
# every member is connected back under the same aliases. Compose's config-hash
# label is left off, so Compose takes the new network as its own.
#
# The record is removed only once every member is back. A run that stops part
# way leaves it, and the next run finishes the change from it, whatever step
# was reached.
#
# Arguments: one "name subnet internal" word triple per network of the list.
# A network the host does not hold, or holds at the right subnet, is left alone.
# Prints one "RESUBNET <name> -> <subnet>" line per network changed.
# Records: $FRONTDOOR_RESUBNET_STATE_DIR (default /var/lib/goat/frontdoor-resubnet).
set -euo pipefail

(( $# % 3 == 0 )) || { echo "usage: $0 name subnet internal [name subnet internal ...]" >&2; exit 2; }
state_dir="${FRONTDOOR_RESUBNET_STATE_DIR:-/var/lib/goat/frontdoor-resubnet}"
mkdir -p "$state_dir"

# The ID of network $1, or nothing when Docker reports the host does not hold
# it. Any other failure to read it returns 1: every caller ends the script on
# that, since it runs in $(...) where set -e does not reach.
net_id() {
    local out err rc=0
    err=$(mktemp)
    out=$(docker network inspect "$1" --format '{{.Id}}' 2>"$err") || rc=$?
    if (( rc == 0 )); then
        rm -f "$err"
        printf '%s\n' "$out"
        return 0
    fi
    if grep -qiE 'no such (network|object)|network .* not found' "$err"; then
        rm -f "$err"
        return 0
    fi
    echo "frontdoor-networks-resubnet: cannot read network $1: $(cat "$err")" >&2
    rm -f "$err"
    return 1
}

# True when container $1 exists, false when Docker reports it does not; any
# other failure to read it stops the script, with the record kept.
exists() {
    local err
    if err=$(docker inspect --type container "$1" 2>&1 >/dev/null); then
        return 0
    fi
    if printf '%s\n' "$err" | grep -qi -e 'no such object' -e 'no such container'; then
        return 1
    fi
    echo "frontdoor-networks-resubnet: cannot read container $1: $err" >&2
    exit 1
}

# The network ID container $2 records for network $1: "none" when it has no
# entry for it, "" when it has one without an ID yet (a stopped container
# connected since it last ran), or the ID.
entry_id() {
    docker inspect "$2" --format \
        "{{with index .NetworkSettings.Networks \"$1\"}}{{.NetworkID}}{{else}}none{{end}}"
}

# True when container $2 is attached to network $1 as it exists now (running or stopped).
attached() {
    local id e
    id=$(net_id "$1") || exit 1
    [[ -n "$id" ]] || return 1
    e=$(entry_id "$1" "$2") || exit 1
    [[ "$e" == "$id" || -z "$e" ]]
}

# Write the record for network $1 (target subnet $2, internal $3).
record() {
    local net="$1" want="$2" internal="$3" labels names c aliases tmp
    labels=$(docker network inspect "$net" --format \
        '{{range $k, $v := .Labels}}{{if ne $k "com.docker.compose.config-hash"}}{{$k}}={{$v}}{{"\n"}}{{end}}{{end}}')
    names=$(docker ps -a --filter "network=$net" --format '{{.Names}}')
    tmp="$state_dir/.$net.tmp"
    {
        echo "want $want"
        echo "internal $internal"
        while IFS= read -r l; do
            [[ -n "$l" ]] && echo "label $l"
        done <<<"$labels"
        while IFS= read -r c; do
            [[ -n "$c" ]] || continue
            aliases=$(docker inspect "$c" --format \
                "{{with index .NetworkSettings.Networks \"$net\"}}{{range .Aliases}}{{.}} {{end}}{{end}}")
            echo "member $c $aliases"
        done <<<"$names"
    } >"$tmp"
    mv "$tmp" "$state_dir/$net"
}

# Bring network $1 to what its record says, from whatever step was reached.
apply() {
    local net="$1" file="$state_dir/$1" want="" internal="" cur kind rest c id e
    local -a labels=() members=() args=() a=()
    while read -r kind rest; do
        case "$kind" in
            want) want="$rest" ;;
            internal) internal="$rest" ;;
            label) labels+=(--label "$rest") ;;
            member) members+=("$rest") ;;
        esac
    done <"$file"
    [[ -n "$want" && -n "$internal" ]] || { echo "frontdoor-networks-resubnet: record $file is incomplete" >&2; exit 1; }

    id=$(net_id "$net") || exit 1
    if [[ -n "$id" ]]; then
        cur=$(docker network inspect "$net" --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
        if [[ "$cur" != "$want" ]]; then
            for rest in "${members[@]}"; do
                c="${rest%% *}"
                if exists "$c" && attached "$net" "$c"; then
                    docker network disconnect --force "$net" "$c"
                fi
            done
            docker network rm "$net" >/dev/null
        fi
    fi
    id=$(net_id "$net") || exit 1
    if [[ -z "$id" ]]; then
        args=(--driver bridge --subnet "$want" "${labels[@]}")
        [[ "$internal" == true ]] && args+=(--internal)
        docker network create "${args[@]}" "$net" >/dev/null
    fi
    for rest in "${members[@]}"; do
        read -r c rest <<<"$rest"
        exists "$c" || continue   # removed since the record was written
        attached "$net" "$c" && continue
        # An entry left from the network before it was recreated: drop it first.
        e=$(entry_id "$net" "$c") || exit 1
        [[ "$e" == none ]] || docker network disconnect --force "$net" "$c"
        a=()
        for x in $rest; do
            a+=(--alias "$x")
        done
        docker network connect "${a[@]}" "$net" "$c"
    done
    rm -f "$file"
    echo "RESUBNET $net -> $want"
}

while (( $# )); do
    net="$1" want="$2" internal="$3"
    shift 3
    if [[ ! -f "$state_dir/$net" ]]; then
        id=$(net_id "$net") || exit 1
        [[ -n "$id" ]] || continue
        cur=$(docker network inspect "$net" --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
        [[ "$cur" == "$want" ]] && continue
        record "$net" "$want" "$internal"
    fi
    apply "$net"
done

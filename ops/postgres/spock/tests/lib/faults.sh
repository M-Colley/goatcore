# shellcheck shell=bash
# Faults injected into the two Spock sites of two-site.sh, for the nightly
# chaos run (ADR 1322; .github/workflows/chaos-nightly.yml). Sourced after
# two-site.sh, which provides PFX, NET, q and ts_wait_ready; not run on its own.
#
# A fault class is one of:
#   none   nothing injected
#   loss   traffic between the two site databases, both directions, loses
#          FAULT_LOSS_PCT percent of packets (default 10) and is delayed
#          FAULT_DELAY_MS ms (default 50) +/- FAULT_JITTER_MS (default 20).
#          tc netem in each site container's network namespace, behind a
#          filter on the other site's address: the harness's own connections
#          (published ports, Kratos, Hydra, the consoles) are not affected.
#          Needs tc, nsenter and passwordless sudo on the host (CI's runner).
#   skew   site B's database runs FAULT_SKEW_SECONDS (default -120: behind)
#          off the host's clock: libfaketime preloaded into an image built
#          from IMAGE (fault_skew_image), with the variables
#          fault_skew_run_args prints given to site B's docker run.
#   kill   site B's database container gets SIGKILL and is started again
#          (fault_kill), at the point the caller chooses.
#
#   fault_valid <class>              0 when <class> is one of the above
#   fault_skew_image <base> <tag>    builds <tag>: <base> with libfaketime
#   fault_skew_run_args              prints the docker run arguments for B
#   fault_skew_verify                B's now() is within 5 s of the setting
#   fault_loss_on / fault_loss_off   the netem on both sites / removed
#   fault_kill <site a|b>            SIGKILL, start, wait until it accepts

FAULT_LOSS_PCT="${FAULT_LOSS_PCT:-10}"
FAULT_DELAY_MS="${FAULT_DELAY_MS:-50}"
FAULT_JITTER_MS="${FAULT_JITTER_MS:-20}"
FAULT_SKEW_SECONDS="${FAULT_SKEW_SECONDS:--120}"
# EPEL 9's build, as the skew image installs it; the preload path is the package's.
FAULT_FAKETIME_LIB=/usr/lib64/libfaketime.so.1

fault_valid() { # fault_valid <class>
  case "$1" in
    none|loss|skew|kill) return 0 ;;
    *) echo "fault: '$1' is not none, loss, skew or kill" >&2; return 2 ;;
  esac
}

fault_int() { # fault_int <name> <value> [signed]  -> refuses a value that is not a whole number
  local re='^[0-9]+$'
  [[ "${3:-}" == signed ]] && re='^[-+]?[0-9]+$'
  [[ "$2" =~ $re ]] || { echo "fault: $1='$2' is not a whole number" >&2; return 2; }
}

fault_skew_image() { # fault_skew_image <base image> <tag>
  local ctx
  ctx="$(mktemp -d)"
  # The pgedge repositories the base image carries are not needed for one
  # EPEL package, and are left out so their outage does not fail the build.
  cat > "$ctx/Dockerfile" <<EOF
FROM $1
USER root
RUN dnf --disablerepo='pgedge*' install -y epel-release \\
 && dnf --disablerepo='pgedge*' install -y libfaketime \\
 && test -f $FAULT_FAKETIME_LIB && dnf clean all
USER postgres
EOF
  docker build -q -t "$2" "$ctx" >/dev/null || { rm -rf "$ctx"; echo "::error::fault: the skew image (libfaketime from EPEL 9) did not build" >&2; return 1; }
  rm -rf "$ctx"
}

fault_skew_run_args() {
  fault_int FAULT_SKEW_SECONDS "$FAULT_SKEW_SECONDS" signed || return 2
  # libfaketime reads a relative offset as a signed number of seconds; the
  # monotonic clock stays real, so timeouts and the WAL writer keep time.
  local off="$FAULT_SKEW_SECONDS"
  [[ "$off" == [-+]* ]] || off="+$off"
  printf '%s\n' -e "LD_PRELOAD=$FAULT_FAKETIME_LIB" -e "FAKETIME=$off" -e FAKETIME_DONT_FAKE_MONOTONIC=1
}

fault_skew_verify() {
  local a b d want="${FAULT_SKEW_SECONDS#+}"
  a="$(q a postgres "SELECT floor(extract(epoch from clock_timestamp()));")"
  b="$(q b postgres "SELECT floor(extract(epoch from clock_timestamp()));")"
  d=$(( b - a ))
  if (( d - want > 5 || want - d > 5 )); then
    echo "::error::fault skew: site B's database clock is ${d}s off site A's, not ${want}s" >&2
    return 1
  fi
  echo "  fault skew: site B's database clock is ${d}s off site A's"
}

fault_pid() { docker inspect -f '{{.State.Pid}}' "$1"; }
fault_ip() { docker inspect -f "{{(index .NetworkSettings.Networks \"$NET\").IPAddress}}" "$1"; }
fault_ns() { # fault_ns <container> <command...>   run in the container's network namespace, as root
  local pid; pid="$(fault_pid "$1")"; shift
  sudo -n nsenter -t "$pid" -n "$@"
}

fault_loss_on() {
  fault_int FAULT_LOSS_PCT "$FAULT_LOSS_PCT" && fault_int FAULT_DELAY_MS "$FAULT_DELAY_MS" \
    && fault_int FAULT_JITTER_MS "$FAULT_JITTER_MS" || return 2
  local s peer ip
  for s in a b; do
    if [[ "$s" == a ]]; then peer=b; else peer=a; fi
    ip="$(fault_ip "$PFX-$peer")"
    [[ -n "$ip" ]] || { echo "::error::fault loss: $PFX-$peer has no address on $NET" >&2; return 1; }
    # Band 3 of a prio qdisc carries netem; only packets to the other site go there.
    fault_ns "$PFX-$s" tc qdisc replace dev eth0 root handle 1: prio
    fault_ns "$PFX-$s" tc qdisc add dev eth0 parent 1:3 handle 30: netem \
      loss "${FAULT_LOSS_PCT}%" delay "${FAULT_DELAY_MS}ms" "${FAULT_JITTER_MS}ms"
    fault_ns "$PFX-$s" tc filter add dev eth0 protocol ip parent 1:0 prio 3 u32 match ip dst "$ip/32" flowid 1:3
  done
}

fault_loss_off() {
  local s
  for s in a b; do
    fault_ns "$PFX-$s" tc qdisc del dev eth0 root 2>/dev/null || true
  done
}

fault_loss_shown() { # fault_loss_shown <site a|b>  -> the netem line on that site, or nothing
  fault_ns "$PFX-$1" tc qdisc show dev eth0 | grep netem || true
}

fault_kill() { # fault_kill <site a|b>
  case "$1" in a|b) ;; *) echo "fault_kill: site '$1' is not a or b" >&2; return 2 ;; esac
  docker kill -s KILL "$PFX-$1" >/dev/null
  docker start "$PFX-$1" >/dev/null
  ts_wait_ready "$PFX-$1"
  echo "    fault kill: $PFX-$1 killed (SIGKILL) and started again"
}

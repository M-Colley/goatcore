#!/usr/bin/env bash
# mint-peering-leaves.sh — mint this side's peering certificates from the
# agreement, so their names are DERIVED rather than typed.
#
# THE DEFECT THIS CLOSES. these were minted by hand, three times,
# and two of the three failed silently:
#
#   - a core certificate carried no SAN for the address its edge dials, so the
#     edge refused the dial with nothing logged at INFO and no error anywhere;
#   - an inward certificate carried a CN the core's ACL did not name, so the
#     link established and matched no subject.
#
# Both present as "it is up and nothing is happening", which is the most
# expensive failure shape this system has. Every name below comes
# out of the agreement, and every address that will be dialled goes in as a SAN.
#
# FOUR CERTIFICATES, and they are not interchangeable:
#
#   outward   presented TO the partner.   CN = fed.<us>.<them>.NN   (ours, derived)
#   inward    presented to OUR core.      CN = fed.<them>.<us>.NN   (the agreed
#             per-partner name our core's ACL matches; signed by OUR CA, so no
#             foreign authority ever reaches a core router — F-424)
#   core      presented BY our core.      CN = the core's own name, with a SAN
#             for every address the edge is configured to dial
#   republisher  presented to OUR core by the outbound republisher.
#             CN = fed.<us>.<them>.republisher.01 (ours, derived; the subject the
#             core fragment `apply` renders admits it to read the offered release
#             sets and write our wire name, nothing else). Never shown to them.
#
# Usage:
#   mint-peering-leaves.sh <agreement.json> <out-dir> [--as <sovereign>]
#                          [--ca-cert <pem>] [--ca-key <pem>]
#                          [--ca-key-age <file.age> --age-identity <keys.txt>]
#                          [--core-cn <name>] [--core-san <san>[,<san>...]]
#                          [--link-ip <ip>] [--rotate] [--min-valid-seconds <n>]
#                          [--request <leaf>=<request.csr> ...] [--key-record <file>]
#   mint-peering-leaves.sh <agreement.json> <probe-dir> --probe <run id>
#                          --probe-kind <forged|impersonate> --issued-record <file>
#                          [--impersonate-for-run <run id> --partner-core-cn <name>
#                           --our-leaves <our peering PKI folder>]
#                          [--as <sovereign>] [CA key flags as above]
#
# EDGE-MADE KEYS (two drivers, gate row B10). With --request peering-outward=<file>
# (and peering-inward), that leaf is signed from the certificate request the edge
# made: its key stays on the edge, and no key file is written here. The request is
# refused (GB-313) unless its subject is exactly CN=<the derived name>, it has no
# extension or attribute, its key is EC P-256 and new, and it is signed with
# SHA-256 or stronger. --key-record (FED_LEAF_KEY_RECORD) names the record of every
# edge key signed for the peering, kept outside <out-dir> (one that resolves inside
# it, links followed, is refused before anything is signed); it is required with
# --request.
#   mint-peering-leaves.sh --check-signing-key <ca-cert.pem>
#                          the CA key, reached as below, is <ca-cert>'s and signs;
#                          nothing is minted or kept (announce runs it)
#
# Environment: FED_CA_CERT, FED_CA_KEY, FED_CA_KEY_FROM_AGE, FED_CA_KEY_AGE,
#              FED_AGE_IDENTITY, FED_CA_KEY_TMP, FED_CORE_CN, FED_CORE_SAN, FED_LINK_IP,
#              FED_LEAF_KEY_RECORD, FED_NEXT_CA_CERT, FED_CA_SIGNING
#
# OUR CA SET (ADR 1242). When the agreement (v2) names our next CA
# (ca_fingerprint_next), <out>/our-ca.pem holds our current CA and then that
# next CA, whose certificate FED_NEXT_CA_CERT gives (goatbuilder sets it while
# our CA's rotation is announced). The next CA's certificate alone is read:
# never its key (announce checks the key with --check-signing-key, which keeps
# nothing). With FED_CA_SIGNING=next
# (goatbuilder sets it once our CA's rotation is switched), our leaves are issued
# and validated under that next CA instead, and the CA key read (FED_CA_KEY or
# the age key, as above) must be the next CA's.
#
# THE CA KEY. An explicit key file (--ca-key, FED_CA_KEY) always wins. Opening
# the deployment's age-encrypted key is opt-in, off by default: only with
# FED_CA_KEY_FROM_AGE=1 (or --ca-key-from-age; goatbuilder sets it from
# goat_federation_ca_key_from_age: true) is the key (--ca-key-age,
# FED_CA_KEY_AGE; the driver derives it from <deploy.state_dir>/<site>-ca/ca.key.age)
# opened with its age identity into a file this run owns: mode 0600 in a fresh
# private directory under FED_CA_KEY_TMP, else memory-backed /dev/shm, else
# $TMPDIR, else /tmp, removed when the script exits, whatever the exit. The key
# is needed only to issue a missing leaf or to rotate.
#
# PROBE LEAVES (--probe). Phase 14's forged-name and impersonation probes hold a leaf
# from our own CA, issued for one acceptance run (federation-acceptance.md §2.4):
#   forged       CN = fed.<us>.<them>.acceptance-forged.<the run id's last part>, a
#                name in our own prefix that no agreement lists
#   impersonate  CN = the partner's core's name (--partner-core-cn; the agreement does
#                not record it), only with --impersonate-for-run naming the same run.
#                It is refused when it is any name our side gives out: anything under
#                fed.<us>., our core's name (FED_CORE_CN or --core-cn, required here)
#                and its SAN names (FED_CORE_SAN), the inward name fed.<them>.<us>.01,
#                every peering's inward name (fed.<any>.<us>.*), a slot's anchor (32
#                hex characters, or a UUID), the names in FED_PROBE_OUR_NAMES and in
#                the group_vars files FED_PROBE_GROUP_VARS lists (zenoh_founder_cn,
#                zenoh_sovereign_peerings' cn and republisher_cn, the release writers
#                and slot anchors), every subject our core's ACL
#                template admits by name (goat-zenoh's config.json5.j2, its literal
#                names and its -trial-peer and .unassigned forms), and every CN and DNS
#                name (a wildcard included) of every certificate anywhere under
#                --our-leaves, compared as TLS compares names. A certificate there that
#                cannot be read, or a folder holding none, refuses it.
# Each is CA:FALSE, clientAuth only, digitalSignature only, with the SAN URI
# urn:goat:acceptance-probe:<run id>, valid from a minute back to FED_PROBE_TTL (900)
# plus 15 minutes. It goes only into <probe-dir>, an empty 0700 folder (never a
# folder of leaves or a trust file), and its certificate facts into the CA's
# issued-certificates record (--issued-record: on a deployment, the record the CA's
# other issuances go to, or a file kept with it). probe-identities.sh calls this.
set -uo pipefail

AGREEMENT=""; OUT=""; AS=""
CA_CERT="${FED_CA_CERT:-}"; CA_KEY="${FED_CA_KEY:-}"
CA_KEY_AGE="${FED_CA_KEY_AGE:-}"; AGE_IDENTITY="${FED_AGE_IDENTITY:-}"
FROM_AGE="${FED_CA_KEY_FROM_AGE:-0}"
CORE_CN_GIVEN="${FED_CORE_CN:-}"
CORE_CN="${FED_CORE_CN:-goat-zenoh}"; CORE_SAN="${FED_CORE_SAN:-}"; LINK_IP="${FED_LINK_IP:-}"
DAYS="${FED_LEAF_DAYS:-90}"
ROTATE=0; MIN_VALID_SECONDS="${FED_LEAF_MIN_VALID_SECONDS:-86400}"
KEY_RECORD="${FED_LEAF_KEY_RECORD:-}"; REQUESTS=()
PROBE_RUN=""; PROBE_KIND=""; IMPERSONATE_FOR=""; PARTNER_CORE_CN=""; ISSUED_RECORD=""; PROBE_FLAGS=0; OUR_LEAVES=""
HELPER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/peering_leaf_material.py"

# The CA key from the deployment's declared source, when no key file is given:
# open_ca_key sets CA_KEY to the opened copy (removed when the script exits,
# whatever the exit), and KEY_WHY to why it was not opened.
RUN_KEY_DIR=""
KEY_WHY=""
cleanup_key() { [ -z "$RUN_KEY_DIR" ] || rm -rf "$RUN_KEY_DIR"; }
open_ca_key() {
  trap cleanup_key EXIT
  trap 'cleanup_key; exit 130' INT
  trap 'cleanup_key; exit 143' TERM
  trap 'cleanup_key; exit 129' HUP
  local key_source why key_parent said
  # Which key: the one rule plan's checks read too (ca_key_source.py).
  key_source="$(python3 "$(dirname "$HELPER")/ca_key_source.py" "$CA_KEY" "$CA_KEY_AGE" "$FROM_AGE")" || {
    echo "[✗] could not read which CA key to use" >&2
    echo "     ops/federation/standup/ca_key_source.py failed; its message is above." >&2
    exit 1
  }
  if [ "$key_source" = age-not-opted-in ]; then
    echo "  CA key: $CA_KEY_AGE is not opened (opt-in: FED_CA_KEY_FROM_AGE=1, or goat_federation_ca_key_from_age: true)" >&2
    KEY_WHY="$CA_KEY_AGE is not opened without the opt-in"
  fi
  if [ "$key_source" = age ]; then
    why=""
    if [ ! -f "$CA_KEY_AGE" ]; then
      why="$CA_KEY_AGE does not exist"
    elif [ -z "$AGE_IDENTITY" ] || [ ! -f "$AGE_IDENTITY" ]; then
      why="no age identity at ${AGE_IDENTITY:-(unset; set FED_AGE_IDENTITY)}"
    elif ! command -v age >/dev/null 2>&1; then
      why="the age command is not installed"
    else
      # FED_CA_KEY_TMP when set; else memory-backed /dev/shm where there is one,
      # so the plaintext never reaches a disk; else $TMPDIR; else /tmp.
      key_parent="${FED_CA_KEY_TMP:-}"
      if [ -z "$key_parent" ]; then
        if [ -d /dev/shm ] && [ -w /dev/shm ]; then key_parent=/dev/shm; else key_parent="${TMPDIR:-/tmp}"; fi
      fi
      RUN_KEY_DIR="$(umask 077 && mktemp -d "$key_parent/fed-ca-key.XXXXXX")" || why="no private temporary directory"
      if [ -z "$why" ]; then
        if ( umask 077 && age -d -i "$AGE_IDENTITY" -o "$RUN_KEY_DIR/ca-key.pem" -- "$CA_KEY_AGE" ) 2>"$RUN_KEY_DIR/age.err"; then
          CA_KEY="$RUN_KEY_DIR/ca-key.pem"
          echo "  CA key: opened $CA_KEY_AGE for this run; the copy is removed when it ends"
        else
          # age repeats a quoted line of a file it cannot read, which is a
          # secret when an identity file is named by mistake: quoted text and
          # anything shaped like an age secret key are never repeated.
          said="$(head -n 1 "$RUN_KEY_DIR/age.err" | sed -e 's/"[^"]*"/"..."/g' -e 's/AGE-SECRET-KEY-[A-Za-z0-9]*/AGE-SECRET-KEY-.../g' | cut -c1-200)"
          why="$CA_KEY_AGE did not open with $AGE_IDENTITY (age: ${said:-no message})"
        fi
      fi
    fi
    # A key is needed only to issue or rotate; a re-run that reuses every leaf
    # goes on without one, and the helper refuses if it does need it.
    [ -z "$why" ] || { echo "  [!] CA key not opened: $why" >&2; KEY_WHY="$why"; }
  fi
}

# --check-signing-key <cert> (ADR 1242, announce): the CA key reached the way
# phase 8 reaches it is the key of the CA in <cert>, and it signs a throwaway
# request, which is verified and thrown away. Nothing is kept.
check_signing_key() {
  local cert="$1" certpub keypub fp
  [ -f "$cert" ] || { echo "[✗] no certificate at $cert" >&2; return 2; }
  if grep -q 'PRIVATE KEY' "$cert"; then
    echo "[✗] $cert holds a private key; give the CA's certificate alone" >&2
    return 1
  fi
  open_ca_key
  if [ -z "$CA_KEY" ] || [ ! -f "$CA_KEY" ]; then
    echo "[✗] no CA key is reachable: set FED_CA_KEY, or opt in to the age-encrypted key with FED_CA_KEY_FROM_AGE=1 (FED_CA_KEY_AGE with FED_AGE_IDENTITY)${KEY_WHY:+; $KEY_WHY}" >&2
    return 1
  fi
  certpub="$(openssl x509 -in "$cert" -noout -pubkey 2>/dev/null)" || { echo "[✗] $cert is not a readable certificate" >&2; return 1; }
  keypub="$(openssl pkey -in "$CA_KEY" -pubout 2>/dev/null)" || { echo "[✗] the CA key phase 8 reaches is not a readable private key" >&2; return 1; }
  if [ "$certpub" != "$keypub" ]; then
    echo "[✗] the CA key phase 8 reaches is not the key of the CA in $cert" >&2
    return 1
  fi
  if ! openssl req -new -key "$CA_KEY" -subj /CN=goatbuilder-ca-key-check 2>/dev/null | openssl req -verify -noout >/dev/null 2>&1; then
    echo "[✗] the CA key phase 8 reaches did not sign a throwaway request" >&2
    return 1
  fi
  fp="$(openssl x509 -in "$cert" -outform DER | openssl dgst -sha256 | sed 's/^.*= *//')"
  echo "  the CA key phase 8 reaches signs under sha256:$fp; nothing was kept"
}

CHECK_CERT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --rotate)   ROTATE=1; shift ;;
    --check-signing-key) CHECK_CERT="$2"; shift 2 ;;
    --min-valid-seconds) MIN_VALID_SECONDS="$2"; shift 2 ;;
    --as)       AS="$2"; shift 2 ;;
    --ca-cert)  CA_CERT="$2"; shift 2 ;;
    --ca-key)   CA_KEY="$2"; shift 2 ;;
    --ca-key-age)   CA_KEY_AGE="$2"; shift 2 ;;
    --age-identity) AGE_IDENTITY="$2"; shift 2 ;;
    --ca-key-from-age) FROM_AGE=1; shift ;;
    --core-cn)  CORE_CN="$2"; CORE_CN_GIVEN="$2"; shift 2 ;;
    --core-san) CORE_SAN="$2"; shift 2 ;;
    --link-ip)  LINK_IP="$2"; shift 2 ;;
    --request)
      case "$2" in
        peering-outward=?*|peering-inward=?*) REQUESTS+=(--request "${2%%=*}" "${2#*=}") ;;
        *) echo "--request takes peering-outward=<file> or peering-inward=<file>, not '$2'" >&2; exit 2 ;;
      esac
      shift 2 ;;
    --key-record) KEY_RECORD="$2"; shift 2 ;;
    --probe)    PROBE_RUN="$2"; shift 2 ;;
    --probe-kind) PROBE_KIND="$2"; PROBE_FLAGS=1; shift 2 ;;
    --impersonate-for-run) IMPERSONATE_FOR="$2"; PROBE_FLAGS=1; shift 2 ;;
    --partner-core-cn) PARTNER_CORE_CN="$2"; PROBE_FLAGS=1; shift 2 ;;
    --issued-record) ISSUED_RECORD="$2"; PROBE_FLAGS=1; shift 2 ;;
    --our-leaves) OUR_LEAVES="$2"; PROBE_FLAGS=1; shift 2 ;;
    -h|--help)  sed -n '2,104p' "$0"; exit 0 ;;
    -*)         echo "unknown flag $1" >&2; exit 2 ;;
    *)          if [ -z "$AGREEMENT" ]; then AGREEMENT="$1"; else OUT="$1"; fi; shift ;;
  esac
done
if [ -n "$CHECK_CERT" ]; then
  check_signing_key "$CHECK_CERT"
  exit $?
fi
[ -n "$AGREEMENT" ] && [ -n "$OUT" ] || { echo "usage: mint-peering-leaves.sh <agreement.json> <out-dir> [--as <sovereign>]" >&2; exit 2; }
[ -f "$AGREEMENT" ] || { echo "no agreement at $AGREEMENT" >&2; exit 2; }

fail() { echo "[✗] $1" >&2; [ -n "${2:-}" ] && printf '     %s\n' "$2" >&2; exit 1; }

# --- the two derived names, read from the agreement, never typed --------------
read -r US THEM OURS_CN THEIRS_CN DERIVED_LINK_IP REPUBLISHER_CN CA_FINGERPRINT NEXT_FINGERPRINT <<EOF
$(python3 - "$AGREEMENT" "$AS" <<'PY'
import json, sys
ag = json.load(open(sys.argv[1]))
want = sys.argv[2] or ""
import re
parties = [p.get("sovereign_id") for p in ag.get("parties", [])]
# A party id goes into certificate names: only the ids an agreement can hold.
if len(parties) != 2 or not all(isinstance(p, str) and re.fullmatch(r"[a-z0-9-]{2,16}", p) for p in parties):
    print("ERR ERR ERR ERR - - - -"); sys.exit(0)
if want:
    if want not in parties:
        print("ERR ERR ERR ERR - - - -"); sys.exit(0)
    us = want
else:
    us = parties[0]
them = [p for p in parties if p != us][0]
# fed.<issuer>.<counterparty>.<ordinal> — spec section 3.1, derived on both sides
def cn(issuer, counterparty): return f"fed.{issuer}.{counterparty}.01"
# The link address the far side dials: parties[0] holds the first of the agreed
# /31 or /30 and parties[1] the second, the rule `goat federate apply` renders.
import ipaddress
link = "-"
subnet = (ag.get("transport") or {}).get("link_subnet", "")
if subnet:
    net = ipaddress.ip_network(subnet)
    hosts = list(net) if net.prefixlen == 31 else list(net.hosts())
    if len(hosts) == 2:
        link = str(hosts[parties.index(us)])
fingerprint = next(p.get("ca_fingerprint", "-") for p in ag["parties"] if p["sovereign_id"] == us)
# Our next CA, read only from an agreement v2 (ADR 1242).
ours = next(p for p in ag["parties"] if p["sovereign_id"] == us)
nxt = ours.get("ca_fingerprint_next") if ag.get("spec") == "federation-agreement/v2" else None
print(us, them, cn(us, them), cn(them, us), link, f"fed.{us}.{them}.republisher.01", fingerprint, nxt or "-")
PY
)
EOF
[ "$US" = "ERR" ] && fail "could not read both parties from the agreement, each an id of 2 to 16 of a-z, 0-9 and -" \
  "Pass --as <sovereign> when the agreement does not say which side we are."

# --- probe mode: refused before anything is opened or written ------------------
usage_err() { echo "[✗] $1" >&2; exit 2; }
if [ -z "$PROBE_RUN" ]; then
  [ "$PROBE_FLAGS" = 0 ] || usage_err "--probe-kind, --impersonate-for-run, --partner-core-cn, --our-leaves and --issued-record go with --probe <run id>"
else
  # Whole-string checks: a value here reaches the signing config and the subject, so a line
  # break or any other character outside the set is refused, never matched line by line.
  [[ "$PROBE_RUN" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,79}$ ]] || usage_err "--probe: that is not a run id"
  [ -n "$ISSUED_RECORD" ] || usage_err "--probe needs --issued-record <file>: every probe leaf goes into our CA's issued-certificates record"
  [ -d "$(dirname "$ISSUED_RECORD")" ] || usage_err "--issued-record: no folder $(dirname "$ISSUED_RECORD")"
  case "$PROBE_KIND" in
    forged)
      [ -z "$IMPERSONATE_FOR" ] || usage_err "--impersonate-for-run is only for --probe-kind impersonate"
      [ -z "$PARTNER_CORE_CN" ] || usage_err "--partner-core-cn is only for --probe-kind impersonate"
      [ -z "$OUR_LEAVES" ] || usage_err "--our-leaves is only for --probe-kind impersonate"
      PROBE_CN="fed.$US.$THEM.acceptance-forged.${PROBE_RUN##*-}" ;;
    impersonate)
      # A leaf bearing another party's name is issued only when the caller names this run.
      [ "$IMPERSONATE_FOR" = "$PROBE_RUN" ] || usage_err "an impersonation leaf needs --impersonate-for-run $PROBE_RUN (the run it is minted for)"
      [ -n "$PARTNER_CORE_CN" ] || usage_err "an impersonation leaf needs --partner-core-cn <the partner's core's name>; the agreement does not record it, and it is never defaulted"
      [[ "$PARTNER_CORE_CN" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]] || usage_err "--partner-core-cn: that is not a name"
      case "$(printf '%s' "$PARTNER_CORE_CN" | tr '[:upper:]' '[:lower:]')" in fed."$US".*) usage_err "--partner-core-cn '$PARTNER_CORE_CN' is in our own prefix fed.$US., which our CA gives out: the impersonation leaf names the partner's core" ;; esac
      [ -n "$OUR_LEAVES" ] && [ -d "$OUR_LEAVES" ] || usage_err "an impersonation leaf needs --our-leaves <our peering PKI folder>: every name our CA issued there is refused"
      [ -n "$CA_CERT" ] || usage_err "no CA certificate: set FED_CA_CERT to OUR OWN CA"
      # Our core's real name, never its default: the guard must refuse the name our core presents.
      [ -n "$CORE_CN_GIVEN" ] || usage_err "an impersonation leaf needs our core's name (FED_CORE_CN or --core-cn); it is never defaulted here, since the leaf must not bear it"
      # Every name our CA gives out by rule, beside what it issued into our PKI folder.
      ISSUED_NAMES=("$CORE_CN" "$OURS_CN" "$THEIRS_CN" "$REPUBLISHER_CN")
      IFS=','; for s in ${FED_PROBE_OUR_NAMES:-}; do [ -z "$s" ] || ISSUED_NAMES+=("$s"); done; unset IFS
      IFS=','; for s in $CORE_SAN; do
        case "$s" in
          DNS:*) ISSUED_NAMES+=("${s#DNS:}") ;;
          *:*|*[0-9].[0-9]*) ;;
          *) ISSUED_NAMES+=("$s") ;;
        esac
      done; unset IFS
      ACL_TEMPLATE="$(dirname "$HELPER")/../../ansible/roles/goat-zenoh/templates/config.json5.j2"
      why=$(FED_PROBE_US="$US" python3 "$(dirname "$HELPER")/probe_leaf_material.py" --check-name "$PARTNER_CORE_CN" "$ACL_TEMPLATE" "$OUR_LEAVES" "${ISSUED_NAMES[@]}") \
        || usage_err "--partner-core-cn: $why"
      PROBE_CN="$PARTNER_CORE_CN" ;;
    *) usage_err "--probe needs --probe-kind forged or impersonate" ;;
  esac
  [ -d "$OUT" ] && [ ! -L "$OUT" ] || usage_err "the probe folder $OUT does not exist (it is made 0700 by the caller)"
  why=$(python3 "$(dirname "$HELPER")/probe_leaf_material.py" --check-folder "$OUT") || usage_err "the probe folder: $why (a probe folder is an empty 0700 directory)"
  [ -n "$CA_CERT" ] || usage_err "no CA certificate: set FED_CA_CERT to OUR OWN CA"
  echo "  probe leaf ($PROBE_KIND) for run $PROBE_RUN: CN $PROBE_CN"
fi

# An address read from the agreement is not one anybody can type wrong. --link-ip
# stays for an agreement carrying no transport member.
[ -n "$LINK_IP" ] || { [ "$DERIVED_LINK_IP" = "-" ] || LINK_IP="$DERIVED_LINK_IP"; }

if [ -z "$PROBE_RUN" ]; then
echo "  agreement names us '$US', counterparty '$THEM'"
echo "  outward CN (to them):   $OURS_CN"
echo "  inward  CN (to core):   $THEIRS_CN   <- the name our core's ACL matches"
echo "  republisher CN (core):  $REPUBLISHER_CN"

# Validate every requested pair before issuing or replacing anything. The CA
# private key is needed only for missing leaves or explicit rotation.
[ -n "$CA_CERT" ] || fail "no CA certificate" "Set FED_CA_CERT to OUR OWN CA."
LEAVES=()
mint() { LEAVES+=(--leaf "$1" "$2" "$3"); }

# Outward: what the partner dials. The link address must be a SAN or their
# name verification fails, and on this software that failure is quiet.
osan="DNS:$OURS_CN"
[ -n "$LINK_IP" ] && osan="$osan,IP:$LINK_IP"
mint peering-outward "$OURS_CN" "$osan"

# Inward: an identity from OUR domain carrying the agreed per-partner CN, which
# is what our core's generated ACL fragment names as its subject.
mint peering-inward "$THEIRS_CN" "DNS:$THEIRS_CN"

# Republisher: our own client of our own core. Both of its sessions dial the core,
# so it needs no SAN beyond its name; the core fragment's `fed-rp-<them>` subject
# matches this CN.
mint republisher "$REPUBLISHER_CN" "DNS:$REPUBLISHER_CN"

# Core: presented BY our core TO this edge. Every address the edge may dial has
# to appear here — a missing SAN is the silent failure this script exists for.
if [ -n "$CORE_SAN" ]; then
  csan="DNS:$CORE_CN"
  IFS=','; for s in $CORE_SAN; do
    case "$s" in
      *:*)           entry="$s" ;;
      *[0-9].[0-9]*) entry="IP:$s" ;;
      *)             entry="DNS:$s" ;;
    esac
    # The CN is already in the list; adding it again from --core-san produces a
    # duplicate SAN, which is legal and reads as carelessness in a certificate
    # someone else has to review.
    case ",$csan," in *",$entry,"*) continue ;; esac
    csan="$csan,$entry"
  done; unset IFS
  mint core "$CORE_CN" "$csan"
else
  echo "  [ ] core certificate SKIPPED — no --core-san given."
  echo "      Pass every address the edge is configured to dial. A core"
  echo "      certificate without a SAN for the dialled address fails name"
  echo "      verification, and the edge logs nothing at INFO when it does."
fi
fi

open_ca_key

if [ -n "$PROBE_RUN" ]; then
  [ -n "$CA_KEY" ] || fail "no CA key: a probe leaf is always issued" "Pass --ca-key, or FED_CA_KEY_FROM_AGE=1 with the age-encrypted key."
  python3 "$(dirname "$HELPER")/probe_leaf_material.py" --out "$OUT" --ca-cert "$CA_CERT" --ca-key "$CA_KEY" \
    --run "$PROBE_RUN" --kind "$PROBE_KIND" --cn "$PROBE_CN" --ttl "${FED_PROBE_TTL:-900}" \
    --issued-record "$ISSUED_RECORD" || exit 1
  exit 0
fi

ARGS=(--out "$OUT" --ca-cert "$CA_CERT" --ca-fingerprint "$CA_FINGERPRINT" --days "$DAYS"
      --min-valid-seconds "$MIN_VALID_SECONDS")
[ -z "$CA_KEY" ] || ARGS+=(--ca-key "$CA_KEY")
[ "$ROTATE" = 0 ] || ARGS+=(--rotate)
[ -z "$KEY_RECORD" ] || ARGS+=(--key-record "$KEY_RECORD")
case "${FED_CA_SIGNING:-}" in
  ""|current) ;;
  next)
    { [ -n "$NEXT_FINGERPRINT" ] && [ "$NEXT_FINGERPRINT" != "-" ]; } || fail "FED_CA_SIGNING=next, and the agreement names no next CA for us" \
      "Our leaves are issued under our next CA only once the agreement both sides confirmed names it (rotate <partner> ca switch)."
    ARGS+=(--sign-with-next) ;;
  *) fail "FED_CA_SIGNING is next or empty, not '${FED_CA_SIGNING}'" ;;
esac
if { [ -n "$NEXT_FINGERPRINT" ] && [ "$NEXT_FINGERPRINT" != "-" ]; }; then
  [ -n "${FED_NEXT_CA_CERT:-}" ] || fail "the agreement names our next CA $NEXT_FINGERPRINT, and FED_NEXT_CA_CERT is not set" \
    "our-ca.pem holds every CA the agreement names for us. Set FED_NEXT_CA_CERT to our next CA's certificate (goatbuilder sets it while our CA's rotation is announced)."
  ARGS+=(--next-ca-cert "$FED_NEXT_CA_CERT" --next-ca-fingerprint "$NEXT_FINGERPRINT")
fi
python3 "$HELPER" "${ARGS[@]}" "${LEAVES[@]}" ${REQUESTS[@]+"${REQUESTS[@]}"} || exit 1

cat <<DONE

  Validated material in $OUT. Wire them to the edge role as:

    goat_zenoh_edge_outward_cert: $OUT/peering-outward.pem
    goat_zenoh_edge_outward_key:  $OUT/peering-outward-key.pem
    goat_zenoh_edge_inward_cert:  $OUT/peering-inward.pem
    goat_zenoh_edge_inward_key:   $OUT/peering-inward-key.pem
    goat_zenoh_edge_partner_cn:   $THEIRS_CN     (set by \`goat federate apply\`)

  And the republisher role, on the core host the edge dials, as:

    goat_fed_republisher_cert:    $OUT/republisher.pem
    goat_fed_republisher_key:     $OUT/republisher-key.pem
    goat_fed_republisher_cn:      $REPUBLISHER_CN     (set by \`goat federate apply\`)

  Our CA is placed beside them as $OUT/our-ca.pem: the CA of the edge's
  inward endpoint (root_ca_certificate_file=) and goat_fed_republisher_core_ca_src.

  The partner's CA — and ONLY the partner's CA — goes in
  goat_zenoh_edge_partner_ca_path. Never in a core router's trust store.

  Or set goat_zenoh_edge_install_certs: true and leave the edge paths unset:
  phase 12 checks these files and the partner CA and installs them on the edge.
DONE

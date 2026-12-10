#!/usr/bin/env bash
# Mint a goatlite founder's own fabric identity and install it as a goat
# context on this laptop (goatlite.md §8, F-610).
#
# A goatlite runs no identity console, so nothing issues its one person the
# welcome package a larger goatnet's console would. The founder already holds
# the goatnet's CA (the render minted it on this laptop), so this mints the
# person leaf from it, the same way the assay probe's leaf is minted:
#
#   - a leaf from this goatnet's CA, CN goat-founder-trial-peer (row `founder`
#     in ops/enrollment/manifests/<goatnet>-certs.yaml, written by the render);
#   - the router subject `founder` (roles/goat-zenoh, rendered where
#     zenoh_founder_cn is set): writes founder/** and `goat hello` under the
#     goatnet's name, reads like every peer;
#   - installed as the goat context <goatnet> under ~/.goat/contexts (or
#     $GOAT_PROFILE_DIR/contexts), mode 0700; the key never leaves this laptop.
#
# With --operator it installs the operator's context instead, <goatnet>-operator,
# from the manifest's leaf `operator` (CN operator-trial-peer, router subject
# `operator`: writes ops/**, reads like every peer). ops/** is what two routers of
# one goatnet carry between sites (ADR 1020), so the cross-site round trip
# (ops/validation/goat-xsite-roundtrip.sh) runs as each site's operator.
#
# The context points at the router on the site's goatlite_host, or, at a site
# that declares none (a joining site on a full preset), on its recorded mesh_ip_a.
#
# OPERATOR-RUN: minting key material is a deliberate act, never a playbook side
# effect. Idempotent: an existing leaf is reused; an installed context whose
# cert already matches is left alone.
#
# Usage:
#   ops/scripts/create-founder-identity.sh <goatnet> [--operator] [--dry-run]
#   ops/scripts/create-founder-identity.sh <goatnet> [--operator] --revoke
set -euo pipefail
die() { echo "create-founder-identity: $*" >&2; exit 1; }
GOATNET="${1:-}"
[ -n "$GOATNET" ] || die "usage: create-founder-identity.sh <goatnet> [--operator] [--dry-run|--revoke]"
MODE=install
LEAF=founder
shift
for arg in "$@"; do
  case "$arg" in
    --dry-run|--revoke) MODE="$arg" ;;
    --operator) LEAF=operator ;;
    *) die "unknown argument: $arg" ;;
  esac
done
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
GV="$REPO/ops/ansible/group_vars/${GOATNET//-/_}_hosts/vars.yml"
MANIFEST="$REPO/ops/enrollment/manifests/${GOATNET}-certs.yaml"
if [ "$LEAF" = operator ]; then
  CN="operator-trial-peer"
  CTX_NAME="$GOATNET-operator"
else
  CN="goat-founder-trial-peer"
  CTX_NAME="$GOATNET"
fi
CTX_ROOT="${GOAT_PROFILE_DIR:-$HOME/.goat}/contexts"
CTX="$CTX_ROOT/$CTX_NAME"

command -v yq >/dev/null || die "yq is required (the same dependency as mint-site-certs.sh)"
command -v openssl >/dev/null || die "openssl is required"
[ -f "$GV" ] || die "no $GV: is $GOATNET a goatnet in this checkout?"
# The router renders the operator subject on every goatnet, the founder subject
# only where zenoh_founder_cn is set.
[ "$LEAF" = operator ] || grep -qE "^zenoh_founder_cn:[[:space:]]*$CN" "$GV" \
  || die "$GOATNET declares no founder (zenoh_founder_cn: $CN in $GV); a goatlite render writes it"
[ -f "$MANIFEST" ] || die "no cert manifest $MANIFEST"
[ "$(yq -r ".leaves[] | select(.name == \"$LEAF\") | .cn" "$MANIFEST")" = "$CN" ] \
  || die "$MANIFEST has no leaf '$LEAF' with cn $CN; re-run the render (goatbuilder standup $GOATNET --to 1)"

if [ "$MODE" = "--revoke" ]; then
  echo "revoking: removing goat context $CTX_NAME at $CTX"
  rm -rf "$CTX"
  if [ "$LEAF" = founder ]; then
    echo "done. The router admits the CN until zenoh_founder_cn leaves $GV and phase 9 re-runs."
  else
    echo "done. The leaf in the manifest's out_dir stays valid until it expires."
  fi
  exit 0
fi

ZONE="$(grep -E '^site_dns_zone:' "$GV" | head -1 | sed -E 's/^site_dns_zone:[[:space:]]*//; s/["'\'']//g; s/[[:space:]]*#.*$//')"
HOST="$(sed -n -E '/^goatlite_host:/{s/^goatlite_host:[[:space:]]*//; s/["'\'']//g; s/[[:space:]]*#.*$//; p; q;}' "$GV")"
if [ -z "$HOST" ]; then
  # A site that is not a goatlite (a joining site on a full preset) has no
  # goatlite_host; its router binds the node's mesh address, which join-node
  # records as mesh_ip_a at phase 10. The last address recorded wins; a placeholder is not an address.
  HOST="$(sed -n 's/^mesh_ip_a:[[:space:]]*"\{0,1\}\([0-9.]*\)"\{0,1\}[[:space:]]*\(#.*\)\{0,1\}$/\1/p' "$GV" | tail -1)"
fi
[ -n "$ZONE" ] || die "$GV lacks site_dns_zone"
[ -n "$HOST" ] || die "$GV declares neither goatlite_host nor a recorded mesh_ip_a (join-node records it at phase 10)"
PORTAL="https://portal.${GOATNET}.${ZONE}"
# A site that runs no portal by its own declarations (a joining site, until the
# goatnet opens a write class) records why in the context as portal_absent, read
# from the same model the endstate grades; goat status then reads its portal row
# as N/A instead of probing a portal that is not there. Empty when it runs one.
PORTAL_ABSENT="$(python3 "$REPO/ops/goatbuilder/endstate/endstate.py" not-running "$GOATNET" portal --root "$REPO" 2>/dev/null | tr -d '"\\' | head -1 || true)"
ROUTER="tls/${HOST}:7447"
ROOT_CERT="$REPO/$(yq -r '.ca.root_cert' "$MANIFEST")"
OUT_DIR="$(yq -r '.out_dir' "$MANIFEST")"; OUT_DIR="${OUT_DIR/#\~/$HOME}"
LEAF_CERT="$OUT_DIR/$LEAF-cert.pem"
LEAF_KEY="$OUT_DIR/$LEAF-key.pem"

echo "goatnet  $GOATNET"
echo "context  $CTX_NAME at $CTX"
echo "router   $ROUTER"
echo "leaf     CN=$CN from $ROOT_CERT"
[ -z "$PORTAL_ABSENT" ] || echo "portal   none at this site: $PORTAL_ABSENT"
if [ "$MODE" = "--dry-run" ]; then
  "$REPO/ops/scripts/mint-site-certs.sh" "$GOATNET" --only "$LEAF" --dry-run
  echo "dry run: would install the context and run 'goat --context $CTX_NAME status'"
  exit 0
fi

"$REPO/ops/scripts/mint-site-certs.sh" "$GOATNET" --only "$LEAF"
[ -f "$LEAF_CERT" ] && [ -f "$LEAF_KEY" ] || die "the mint left no pair at $OUT_DIR"
subject="$(openssl x509 -in "$LEAF_CERT" -noout -subject)"
case "$subject" in *"CN=$CN"*|*"CN = $CN"*) ;; *) die "leaf subject is '$subject', not CN=$CN" ;; esac
openssl verify -CAfile "$ROOT_CERT" "$LEAF_CERT" >/dev/null || die "leaf does not chain to $ROOT_CERT"

want="$(openssl x509 -in "$LEAF_CERT" -noout -fingerprint -sha256)"
have=""; [ -f "$CTX/mtls.cert.pem" ] && have="$(openssl x509 -in "$CTX/mtls.cert.pem" -noout -fingerprint -sha256)"
if [ "$have" = "$want" ]; then
  echo "installed: the context already holds this leaf"
  # Only the portal_absent line follows the site's declarations again; every
  # other line of the installed profile is left as it is.
  if [ -f "$CTX/profile.toml" ]; then
    kept="$(grep -v '^portal_absent = ' "$CTX/profile.toml" || true)"
    ( umask 077
      { printf '%s\n' "$kept"; [ -z "$PORTAL_ABSENT" ] || printf 'portal_absent = "%s"\n' "$PORTAL_ABSENT"; } > "$CTX/profile.toml.new"
      mv "$CTX/profile.toml.new" "$CTX/profile.toml" )
  fi
else
  echo "installing the context"
  ( umask 077
    mkdir -p "$CTX"; chmod 700 "$CTX"
    cp "$LEAF_CERT" "$CTX/mtls.cert.pem"
    cp "$LEAF_KEY" "$CTX/mtls.key.pem"
    cp "$ROOT_CERT" "$CTX/ca-roots.pem"
    [ -f "$CTX/portal.token" ] || : > "$CTX/portal.token"
    cat > "$CTX/profile.toml" <<TOML
portal_endpoint = "$PORTAL"
router_endpoint = "$ROUTER"
device_id = "$LEAF-$GOATNET"
goatnet = "$GOATNET"
TOML
    [ -z "$PORTAL_ABSENT" ] || printf 'portal_absent = "%s"\n' "$PORTAL_ABSENT" >> "$CTX/profile.toml"
  )
fi

if command -v goat >/dev/null; then
  # goat status exits non-zero when any layer fails (a context with no portal
  # key fails the portal row), and under pipefail that would fail the pipe even
  # when the session row is ok; read the output, then the session row.
  status_json="$(goat --context "$CTX_NAME" status --json --timeout 20 2>/dev/null || true)"
  if printf '%s' "$status_json" | grep -q '"session":{"ok":true'; then
    echo "verified: goat --context $CTX_NAME status opens an mTLS session to the router"
  else
    echo "installed, not yet verified: 'goat --context $CTX_NAME status' opened no session." >&2
    if [ "$LEAF" = founder ]; then
      echo "The router admits the founder after phase 9 runs with zenoh_founder_cn set; your laptop must reach $HOST on port 7447." >&2
    else
      echo "Every router admits $CN (subject operator) once phase 9 has run; your laptop must reach $HOST on port 7447." >&2
    fi
    exit 3
  fi
else
  echo "installed; 'goat' is not on PATH, so the session was not checked."
fi

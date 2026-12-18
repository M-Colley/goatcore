#!/usr/bin/env bash
# card-crl-sync.sh — build the one revocation file the card sign-in proxy's nginx
# loads (`ssl_crl`), or refuse.
#
# nginx checks revocation for every certificate in a card's chain, so the file must
# hold a current CRL from EVERY CA in every enabled profile's trust bundle. For each
# profile ID this reads
#   <pki-dir>/<ID>/ca-bundle.pem   the profile's CAs (the role's trust anchors)
#   <pki-dir>/<ID>/crl/*           staged CRLs, one per file, PEM or DER
#   <pki-dir>/<ID>/crl-urls        optional: one http(s) URL per line; each is fetched
#                                  into crl/ when it parses as a CRL
# and takes, per CA, the newest CRL that the CA's own key signed and that is inside
# its thisUpdate..nextUpdate window. The CRLs already installed in OUT are candidates
# too, so an older CRL (a replayed download, a stale staged file) never displaces a
# newer one. When any CA of any profile has no such CRL, nothing is written and the
# exit is 1: OUT keeps its last good content, and nginx refuses that CA's cards by
# itself once the CRL it holds passes nextUpdate.
#
# Usage: card-crl-sync.sh --pki-dir DIR --out FILE [--reload COMPOSE_DIR] ID [ID...]
# Exit:  0 OUT is current and unchanged; 3 OUT was replaced; 4 OUT is current but a
#        crl-urls source could not be fetched or was not a CRL; 1 refused (see stderr).
# With --reload, a replaced OUT is followed by `nginx -s reload` in the compose project.
# Needs openssl, GNU date, and curl when a crl-urls file exists.
set -euo pipefail

PKI_DIR="" OUT="" RELOAD=""
usage() { echo "usage: card-crl-sync.sh --pki-dir DIR --out FILE [--reload COMPOSE_DIR] ID [ID...]" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --pki-dir) [ $# -ge 2 ] || usage; PKI_DIR="$2"; shift 2 ;;
    --out)     [ $# -ge 2 ] || usage; OUT="$2"; shift 2 ;;
    --reload)  [ $# -ge 2 ] || usage; RELOAD="$2"; shift 2 ;;
    -*)        usage ;;
    *)         break ;;
  esac
done
[ -n "$PKI_DIR" ] && [ -n "$OUT" ] && [ $# -gt 0 ] || usage

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
NOW="$(date -u +%s)"
PROBLEMS="$TMP/problems"; : > "$PROBLEMS"
FETCH_FAILED=0
warn() { echo "card-crl-sync: $*" >&2; }

# split_pem FILE PREFIX LABEL — one file per PEM block of that label: PREFIX1.pem ...
split_pem() {
  awk -v p="$2" -v b="-----BEGIN $3-----" -v e="-----END $3-----" '
    $0 == b { n++; on = 1 }
    on      { print > (p n ".pem") }
    $0 == e { on = 0; close(p n ".pem") }' "$1"
}

# to_pem SRC DST — SRC is one CRL, PEM or DER.
to_pem() {
  openssl crl -in "$1" -inform PEM -out "$2" 2>/dev/null ||
    openssl crl -in "$1" -inform DER -out "$2" 2>/dev/null
}

# crl_signed_by CRL CA — the CRL's signature verifies under this one CA certificate.
crl_signed_by() {
  local out
  out="$(openssl crl -in "$1" -CAfile "$2" -noout 2>&1)" || return 1
  grep -q '^verify OK' <<<"$out"
}

# add_candidate PEMCRL LIST — append "issuer-hash<TAB>thisUpdate<TAB>nextUpdate<TAB>path"
# (epoch seconds). A CRL with no nextUpdate, or dates that do not parse, is not listed.
add_candidate() {
  local info hash last next
  info="$(openssl crl -in "$1" -noout -hash -lastupdate -nextupdate 2>/dev/null)" || return 1
  # OpenSSL 3.x labels the line; 1.x prints the bare hash. One value: a labelled line
  # matches both expressions once its label is stripped.
  hash="$(sed -n -e 's/^issuer name hash=//p' -e '/^[0-9a-f]\{8\}$/p' <<<"$info" | head -n 1)"
  last="$(date -u -d "$(sed -n 's/^lastUpdate=//p' <<<"$info")" +%s 2>/dev/null)" || return 1
  next="$(date -u -d "$(sed -n 's/^nextUpdate=//p' <<<"$info")" +%s 2>/dev/null)" || return 1
  [ -n "$hash" ] || return 1
  printf '%s\t%s\t%s\t%s\n' "$hash" "$last" "$next" "$1" >> "$2"
}

# The CRLs nginx holds now: candidates for every profile.
INSTALLED="$TMP/installed.list"; : > "$INSTALLED"
if [ -s "$OUT" ]; then
  split_pem "$OUT" "$TMP/installed-" "X509 CRL"
  for f in "$TMP"/installed-*.pem; do
    [ -e "$f" ] || continue
    add_candidate "$f" "$INSTALLED" || true
  done
fi

: > "$TMP/out.pem"
: > "$TMP/seen"
n=0
for id in "$@"; do
  case "$id" in */*|.*|"") echo "profile id '$id' is not a directory name" >> "$PROBLEMS"; continue ;; esac
  dir="$PKI_DIR/$id"
  work="$TMP/p$((++n))"; mkdir -p "$work"
  if [ ! -s "$dir/ca-bundle.pem" ]; then
    echo "$id: $dir/ca-bundle.pem is missing or empty" >> "$PROBLEMS"; continue
  fi
  split_pem "$dir/ca-bundle.pem" "$work/ca-" "CERTIFICATE"
  if ! ls "$work"/ca-*.pem >/dev/null 2>&1; then
    echo "$id: $dir/ca-bundle.pem holds no certificate" >> "$PROBLEMS"; continue
  fi

  # Fetch the profile's declared sources. A download replaces its file in crl/ only
  # when it parses as a CRL; whether it is used is decided below like any staged file.
  if [ -f "$dir/crl-urls" ]; then
    command -v curl >/dev/null || { echo "$id: $dir/crl-urls exists but curl is not installed" >> "$PROBLEMS"; continue; }
    mkdir -p "$dir/crl"
    k=0
    while IFS= read -r url || [ -n "$url" ]; do
      case "$url" in ''|'#'*) continue ;; esac
      dest="$dir/crl/fetched-$(printf '%s' "$url" | sha256sum | cut -c1-16).crl"
      got="$work/fetch-$((++k))"
      since=(); [ -f "$dest" ] && since=(-z "$dest")
      if ! curl -fsS --proto '=http,https' --max-time 300 --max-filesize 536870912 \
             ${since[@]+"${since[@]}"} -o "$got" "$url"; then
        warn "$id: could not fetch $url"; FETCH_FAILED=1; continue
      fi
      [ -s "$got" ] || continue                      # not modified since the last fetch
      if to_pem "$got" "$got.pem"; then
        install -m 0644 "$got.pem" "$dest.new" && mv -f "$dest.new" "$dest"
      else
        warn "$id: $url did not return a CRL; kept the last download"; FETCH_FAILED=1
      fi
    done < "$dir/crl-urls"
  fi

  cands="$work/cands.list"; cp "$INSTALLED" "$cands"
  c=0
  for f in "$dir"/crl/*; do
    [ -f "$f" ] || continue
    pem="$work/crl-$((++c)).pem"
    if ! to_pem "$f" "$pem" || ! add_candidate "$pem" "$cands"; then
      echo "$id: $f is not a CRL with a nextUpdate (one CRL per file, PEM or DER)" >> "$PROBLEMS"
    fi
  done

  for ca in "$work"/ca-*.pem; do
    subject="$(openssl x509 -in "$ca" -noout -subject -nameopt RFC2253 | sed 's/^subject=//')"
    ca_hash="$(openssl x509 -in "$ca" -noout -subject_hash)"
    best="" best_last=-1 why="no CRL from it is staged in $dir/crl/"
    while IFS=$'\t' read -r hash last next path; do
      [ "$hash" = "$ca_hash" ] || continue
      if ! crl_signed_by "$path" "$ca"; then why="a CRL names it as issuer but its key did not sign it"; continue; fi
      if [ "$last" -gt "$NOW" ]; then why="its CRL is not valid yet (thisUpdate is in the future)"; continue; fi
      if [ "$next" -le "$NOW" ]; then why="its newest CRL is past nextUpdate ($(date -u -d "@$next" +%Y-%m-%dT%H:%M:%SZ))"; continue; fi
      if [ "$last" -gt "$best_last" ]; then best="$path"; best_last="$last"; fi
    done < "$cands"
    if [ -z "$best" ]; then
      echo "$id: CA '$subject': $why" >> "$PROBLEMS"; continue
    fi
    sum="$(sha256sum < "$best" | cut -d' ' -f1)"
    if ! grep -qx "$sum" "$TMP/seen"; then
      echo "$sum" >> "$TMP/seen"
      cat "$best" >> "$TMP/out.pem"
    fi
  done
done

if [ -s "$PROBLEMS" ]; then
  warn "refused: every CA of every enabled profile needs a current CRL signed by it."
  sed 's/^/card-crl-sync:   /' "$PROBLEMS" >&2
  warn "$OUT was not changed. Stage the CRLs (or fix crl-urls) and run again."
  exit 1
fi

rc=0
if ! cmp -s "$TMP/out.pem" "$OUT" 2>/dev/null; then
  mkdir -p "$(dirname "$OUT")"
  install -m 0644 "$TMP/out.pem" "$OUT.new"
  mv -f "$OUT.new" "$OUT"
  rc=3
  echo "card-crl-sync: $OUT replaced ($(grep -c 'BEGIN X509 CRL' "$OUT") CRLs for: $*)"
else
  echo "card-crl-sync: $OUT unchanged ($(grep -c 'BEGIN X509 CRL' "$OUT") CRLs for: $*)"
fi

# nginx reads the file only when it loads its configuration. Reload after a change,
# and again while an earlier reload has not been seen to succeed.
if [ -n "$RELOAD" ] && { [ "$rc" -eq 3 ] || [ ! -e "$OUT.loaded" ] || [ "$OUT" -nt "$OUT.loaded" ]; }; then
  if (cd "$RELOAD" && docker compose exec -T nginx nginx -s reload); then
    touch "$OUT.loaded"
  else
    warn "$OUT is current but nginx did not reload; it still holds the previous CRLs."
    exit 1
  fi
fi

[ "$FETCH_FAILED" -eq 0 ] || { warn "$OUT is current, but a crl-urls source failed (above)."; exit 4; }
exit "$rc"

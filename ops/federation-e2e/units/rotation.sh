#!/usr/bin/env bash
# units/rotation.sh — gate row B3 (docs/design/goatbuilder-v1-gate.md), the proving scenario of
# docs/design/federation-key-rotation.md §6: each key rotated in turn on a running peering,
# the command run again on both sides, and a continuous flow of samples throughout.
#
# The peering is units/forwarder-gb.sh's ({B} behind NAT, listening through the forwarder
# goatbuilder.yaml declares and goatbuilder applies, so the carrier key is covered: a carrier
# rotation's phase 2 gives the forwarder the edge's new key itself). {A} then {B} rotate each
# key, the catalog's first and second. Then a flow of one numbered sample a second runs each way
# (lib/flow.sh), with a reader on each receiving core that records each number's arrival
# time (lib/samples.py), for the whole scenario. For each key in turn (leaves, carrier,
# transport, signing), {A} rotates it and then {B}: the material is read before and after,
# `goatbuilder federate rotate <partner> <key>` runs on the rotating side (for the leaves,
# followed by phase 10's admission and phases 11 to 13, as an operator does), and the checks of
# §6 read what changed, what did not, what was retired, what a rerun of the ordinary command
# does, and which numbers each reader missed during the key's step (samples-<key>). For the
# leaves, "retired" is the exposure the design states: the old leaf, kept before the side
# rotates, still authenticates at the far edge until its notAfter, and the seconds left are
# recorded (old-retired-leaves, rot-leaves-exposure.txt).
#
# A key the goatbuilder under test refuses to rotate (GB-189, designed and not built,
# GB-282, our CA's rotation, from a build before ADR 1242's stages,
# GB-312, a carrier whose forwarder is declared by hand,
# GB-317, a carrier on a side with no forwarder (on the side the unit gives no forwarder,
# {A}, that is the design: the carrier is the forwarder's, so that side's own carrier checks
# are NOT APPLICABLE and the key's checks read the other side's rotation),
# or one of the IPsec rotation's refusals, GB-298, GB-303, GB-309 and GB-328; a
# build before GB-317 refused that with GB-189) is not a failure of the run: its checks are marked
# BLOCKED with the refusal's own words, and the unit goes on to the next key. A rotation that
# is attempted and fails stops the unit. The partner's step after a signing rotation is
# units/rotation-keys.d/signing.sh's (§5, ADR 1289). The forced SPIRE CA rotation that §6
# puts last is not driven yet, and its check reads BLOCKED.
# shellcheck source=/dev/null
. "$HERE/units/pair.sh"
# shellcheck source=/dev/null
. "$HERE/units/forwarder-gb.sh"
eval "$(declare -f unit_main | sed '1s/^unit_main /rot_peering_up /')"
# The peering is goatbuilder's own route (units/nohand.sh): every goatbuilder call after it
# carries that route's environment (oc_env, then oc_env_more: no FED_CORE_CN unless a run
# showed it is needed, the slot check and acceptance surfaces as the route gives them),
# never lib/engine.sh's drive() values. drive_x and drive_rotate below are made from this
# drive, so the rotate, the partner's steps and the rerun all carry it.
drive() { # $1 sovereign, $2 them, $3 avenue, $4 from, $5 to
  local s="$1" them="$2" from="$4" to="$5" h; h="$(drv_host "$1")"
  oc_env "$s" "$them"; oc_env_more "$s" "$them"
  docker exec "${OC_ENV[@]}" -w /opt/goat "$h" goatbuilder -C /opt/goat --yes federate "$them" --as "$s" --from "$from" --to "$to"
}
# Strict acceptance from one side: the route's own run, with the drill's probe launcher.
# It runs in this shell (oc_accept needs this shell's settings), never under rec's bash -c.
accept_as() { # $1 sovereign, $2 them, $3 avenue
  oc_accept "$1" "$2"
}
# The route's environment is made by functions of this shell (oc_env, the loop's oc_env_more)
# from values of this shell, so every step that reaches goatbuilder runs here, in a
# subshell of this one (rot_here), and rec records its output; never under rec's bash -c,
# where none of them is defined.
export -f drive
# rot_here <output file> <command...>: the command in a subshell of this shell, its output
# to the file; returns its exit status.
rot_here() { local o="$1"; shift; ( "$@" ) > "$o" 2>&1; }
# Phase 10's admission on side $2 for its peering with $3, recorded as step $1. A failed one
# stops the unit there: the steps after it would run on a driver that may be behind its trunk,
# so they read BLOCKED with this reason instead.
# ROT_ADMIT_OWED=1: phases 11 to 13 follow, so the admission owes the core's restart to phase
# 12's joint restart (ADMIT_RESTART_OWED, lib/engine.sh).
rot_admit() { # $1 step, $2 side, $3 partner
  local f="$FAILS"
  rec "$1" -- bash -c "FAILS=0; ADMIT_RESTART_OWED='${ROT_ADMIT_OWED:-}' ADMIT_READMIT=1 review_and_admit '$2' '$3' '$N-rot'; [ \"\$FAILS\" = 0 ]"
  [ "$FAILS" = "$f" ] || die "$1 failed: $2's admission of its peering with $3 did not complete, so the steps after it are not run"
}
# shellcheck source=/dev/null
. "$HERE/lib/flow.sh"

# Our CA fingerprints as an operator reads them aloud: from the CA files the lab minted for
# a side ($WORK/<side>/keys), never from the package phase 5 compares them with.
# The fingerprint goatbuilder gives a CA: sha256 over its DER.
rot_ca_fp() { # $1 a PEM certificate on this host
  printf 'sha256:%s\n' "$(openssl x509 -in "$1" -outform DER | sha256sum | cut -d' ' -f1)"
}
export -f rot_ca_fp
# The CA side $1 issues under now: the setup's ca, then each new one the site's CA as
# goatbuilder reads it moves to.
rot_ca_now() { # $1 side (units/rotation-keys.d/ca.sh writes keys/ca-now)
  cat "$WORK/$1/keys/ca-now" 2>/dev/null || echo ca
}

# The partner's phase 5 flags: one --partner-ca-fingerprint per CA of side $1 named, read
# from the CA files the lab minted, as an operator reads their own CA aloud on the call. Phase 5
# compares them with the CA set our package names, so they never come from the package.
rot_ca_partner_fps() { # $1 side, $2... CA names
  local s="$1" n out=""; shift
  for n in "$@"; do out="$out --partner-ca-fingerprint $(rot_ca_fp "$WORK/$s/keys/$n.pem")"; done
  echo "${out# }"
}

# Per-key extensions: every units/rotation-keys.d/*.sh, read in name order. A file that
# defines rot_partner_step_<key> runs the partner's step for that key (arguments: the
# rotating side, the partner, the side's order first or second) in place of the unit's own
# step or BLOCKED mark for it, in rot_one. No file is needed: without one, nothing changes.
rot_load_key_steps() {
  local f
  for f in "$HERE"/units/rotation-keys.d/*.sh; do
    [ -f "$f" ] || continue
    # shellcheck source=/dev/null
    . "$f"
  done
}
rot_load_key_steps

# FE2E_ROT_KEYS: a subset of the keys, in this order, for a run that measures some of them
# (a key left out is not rotated and its checks are not recorded). ca is our CA's rotation in
# stages (announce, switch, retire), ca-gap its gap rotation with --compromised, and
# ca-distrust the partner distrusting a CA we announced, all from units/rotation-keys.d/ca.sh.
# ca-distrust runs before ca: it leaves each side announcing another next CA, which ca's own
# announce replaces.
# Every key the scenario knows; the kept checks read all of them, whichever the run rotates.
ROT_ALL_KEYS="leaves carrier transport signing ca-distrust ca ca-gap"
ROT_KEYS="${FE2E_ROT_KEYS:-$ROT_ALL_KEYS}"

# drive with more arguments for the command (DRIVE_EXTRA, split on spaces): the partner's
# step passes --accept-partner-package with it.
# shellcheck disable=SC2016 # $DRIVE_EXTRA is written into drive_x's body, expanded when it runs
eval "$(declare -f drive | sed '1s/^drive /drive_x /; s/\(goatbuilder -C \/opt\/goat --yes federate .*--to "\$to"\)$/\1 $DRIVE_EXTRA/')"
export -f drive_x
# Phase 10 of the leaves leg runs lib/engine.sh's review_and_admit in rec's child shell.
export -f review_and_admit admit_by_role core_declare role_peerings_declared rec
export ACL_ASSEMBLE REC
# drive's environment for `goatbuilder federate rotate <partner> <key>` (ROT_KEY): the rotation
# re-runs phases (8 for the leaves, 3 after a carrier or transport key), which read the same
# values as the command does (FED_CA_CERT/KEY, FED_WORK, GOAT_CONTEXT, the signing key, the
# directory). drive() is copied with only its goatbuilder command swapped, and the copy is
# refused when the swap finds no line or changes any line but that one. ROT_ARGS, split on
# spaces, follows the key: a ca stage's words (`ca announce --next-ca <pem>`,
# units/rotation-keys.d/ca.sh); a key with none leaves it unset.
make_drive_rotate() {
  eval "$(declare -f drive | sed '1s/^drive /drive_rotate /; s/goatbuilder -C \/opt\/goat --yes federate "\$them" --as "\$s" --from "\$from" --to "\$to"$/goatbuilder -C \/opt\/goat --yes federate rotate "$them" "$ROT_KEY" ${ROT_ARGS-} --as "$s"/')"
  # shellcheck disable=SC2016 # the literal text of the swapped line, not an expansion
  declare -f drive_rotate | grep -q 'federate rotate "\$them" "\$ROT_KEY"' \
    || die "rotation.sh: drive() no longer has the command line drive_rotate swaps; update the sed above"
  local changed
  changed="$(diff <(declare -f drive | sed 1d) <(declare -f drive_rotate | sed 1d) | grep -c '^[<>]' || true)"
  [ "$changed" = 2 ] \
    || die "rotation.sh: drive_rotate differs from drive() in $changed diff lines, not the one swapped command line (2); update the sed above"
}
make_drive_rotate
export -f drive_rotate

# Every stop goes through here: the flows are stopped first, so none keeps releasing.
rot_die() {
  local l; for l in a2b b2a; do [ -e "$RECORD/flow-$l.pid" ] && touch "$RECORD/flow-$l.stop"; done
  die "$@"
}

# The material each key is, as the checks compare it. $1 side, $2 key.
rot_material() {
  local s="$1" k="$2" them h; them="$(other "$s")"; h="$(drv_host "$s")"
  case "$k" in
    leaves) docker exec "$h" sh -c "for f in /var/lib/goat-federation/$them/pki/peering-*.pem /var/lib/goat-federation/$them/pki/republisher.pem /var/lib/goat-federation/$them/pki/core.pem; do case \$f in *-key.pem) ;; *) [ -f \$f ] && printf '%s %s\n' \"\$(basename \$f)\" \"\$(openssl x509 -in \$f -noout -serial)\" ;; esac; done" ;;
    transport) docker exec "$HP-$s-edge" wg show "$(iface "$s" "$them")" public-key ;;
    carrier) if [ "$s" = "$NATED" ]; then docker exec "$HP-$s-edge" wg show wg-carry0 public-key; else echo "no carrier on $s"; fi ;;
    signing)
      # What a signing rotation changes: the seed this side signs for this peering with (this
      # peering's edge group's goat_federation_signing_key, else FED_SIGNING_KEY as the drive
      # passes it, fe2e_signing_key), by digest alone, since the writable copy signing.sh makes
      # before the rotation holds the same seed under another path; and this party's
      # verifying key as the partner's keyring holds it (spec §5.1).
      docker exec "$h" sh -c "k=\$(grep -hoE '^goat_federation_signing_key:[[:space:]]*\\S+' /opt/goat/ops/ansible/group_vars/${them}_edge/*.yml 2>/dev/null | head -1 | sed 's/^[^:]*:[[:space:]]*//; s/[\"\x27]//g'); k=\${k:-$(fe2e_signing_key "$s")}; printf 'seed %s\n' \"\$(sha256sum \"\$k\" | cut -d' ' -f1)\""
      docker exec "$(drv_host "$them")" sh -c "grep -E '^$s=' /var/lib/goat-federation/$s/keys.txt | sed 's/^/in the partner keyring: /'" ;;
    ca|ca-gap|ca-distrust) rot_ca_material "$s" ;;
  esac
}
export -f rot_material

rot_all_material() { # $1 side, $2 file
  local k; for k in $ROT_ALL_KEYS; do echo "## $k"; rot_material "$1" "$k"; done > "$2" 2>&1
}

# The checks of one key on one side, and of the key itself, as the catalog names them.
# What a refusal of key $1 on side $2 (first|second) marks, one "<check>\t<why>" per line:
# "refused" for the refused side's own checks and the key's (its samples and old-retired
# checks need both sides rotated). The other side's checks are never marked: it runs its own
# rotate and records its own result, and a mark outranks a passing step.
rot_refused_marks() { # $1 key, $2 first|second
  local k="$1" o="$2" c
  for c in $(rot_checks "$k" "$o"); do printf '%s\trefused\n' "$c"; done
  for c in $(rot_checks "$k" first); do case "$c" in *-first|*-first-ran) ;; *) [ "$o" = first ] || printf '%s\trefused\n' "$c" ;; esac; done
  return 0
}

rot_checks() { # $1 key, $2 first|second
  local k="$1" o="$2" c
  for c in "rotate-$k-$o-ran" "rotated-$k-$o" "kept-$k-$o" "partner-kept-$k-$o" "acceptance-$k-$o" "rerun-after-$k-$o"; do echo "$c"; done
  [ "$k" = signing ] && echo "partner-keyring-$o"
  # Our CA's stages, each with its own checks (units/rotation-keys.d/ca.sh).
  case "$k" in
    ca) for c in announced partner-step-announce file-both switch-ran switched leaves-next kept-switch profile-next retire-ran retired partner-step-retire file-next kept-retire; do echo "ca-$c-$o"; done
        echo "acceptance-ca-announce-$o"; echo "acceptance-ca-switch-$o" ;;
    ca-gap) for c in profile-next recorded partner-step resumed-ran leaves-next file-next; do echo "ca-gap-$c-$o"; done ;;
    ca-distrust) for c in announced partner-step ran refuses-package recovery-gap recovery-recorded partner-step-after recovery-resumed recovery-leaves recovered; do echo "ca-distrust-$c-$o"; done
        echo "ca-distrusted-$o"; echo "acceptance-ca-distrusted-$o" ;;
  esac
  [ "$o" = first ] && { echo "samples-$k"; case "$k" in leaves|carrier|transport|ca|ca-gap) echo "old-retired-$k" ;; esac; }
  return 0
}

# The keys this run refused, each with the refusal's first line.
ROT_REFUSED=""

# One snapshot file of a side's material. A side's own snapshot is named for it alone;
# the partner's, taken while the other side rotates, carries both names, so the second
# rotation never overwrites the first side's own before-file.
rot_snap() { # $1 key, $2 whose material, $3 the rotating side, $4 before|after
  if [ "$2" = "$3" ]; then echo "$RECORD/rot-$1-$2-$4.txt"
  else echo "$RECORD/rot-$1-$3-partner-$2-$4.txt"; fi
}

# One key's round: {A} then {B}. Each side whose rotation ran writes its window, from its
# rotation to the end of its partner's step and the acceptance after it: the samples check
# takes a lossy gap only inside one. A side whose rotation did not run (ROT_NA) writes none.
rot_key_round() { # $1 key
  local k="$1" s t0
  for s in "$A" "$B"; do
    t0="$(date +%s.%N)"
    rot_one "$k" "$s"
    [ -n "${ROT_NA:-}" ] || printf '%s\tside-start\t%s\n%s\tside-end\t%s\n' "$t0" "$s" "$(date +%s.%N)" "$s" >> "$RECORD/rot-$k.window"
  done
}

# First or second: the catalog's {A} and {B}, whichever side is behind the NAT.
rot_ord() { # $1 side
  if [ "$1" = "$A" ]; then echo first; else echo second; fi
}

rot_one() { # $1 key, $2 side
  local k="$1" s="$2" them h out rc ord c o why; them="$(other "$s")"; h="$(drv_host "$s")"
  ord="$(rot_ord "$s")"; ROT_NA=""
  # A side runs its own rotate even after the other side's refusal: a refusal changes
  # nothing, and each side's own answer is the evidence (GB-312 on one side, GB-317 on the other).
  local sb sa pb pa
  sb="$(rot_snap "$k" "$s" "$s" before)"; sa="$(rot_snap "$k" "$s" "$s" after)"
  pb="$(rot_snap "$k" "$them" "$s" before)"; pa="$(rot_snap "$k" "$them" "$s" after)"
  rot_all_material "$s" "$sb"
  rot_all_material "$them" "$pb"
  out="$RECORD/rot-$k-$s-rotate.out"
  if [ "$k" = leaves ]; then rot_keep_old_leaf "$s"; fi
  # A key's file in rotation-keys.d may give the words after `rotate <partner>` (rot_rotate_args_<key>:
  # the key goatbuilder names, then its stage and flags) and prepare the side first
  # (rot_before_<key>); without them the key is the harness's own name and nothing is prepared.
  local rk="$k" ra=""
  if declare -F "rot_rotate_args_$k" >/dev/null; then
    read -r rk ra <<EOF_ARGS
$("rot_rotate_args_$k" "$s")
EOF_ARGS
  fi
  if declare -F "rot_before_$k" >/dev/null; then "rot_before_$k" "$s" "$them"; fi
  rc=0; ROT_KEY="$rk" ROT_ARGS="$ra" drive_rotate "$s" "$them" goatbuilder 0 0 > "$out" 2>&1 || rc=$?
  why="$(grep -m1 -oE '(GB-189|GB-282|GB-298|GB-303|GB-309|GB-312|GB-317|GB-328|GB-495|GB-496)[^|]*' "$out" || true)"
  if [ "$rc" != 0 ] && [ -n "$why" ]; then
    # A refusal changes nothing: both sides' material is read again and compared with the
    # material before it, the edge's live carrier pair is shown, and no carrier key was set
    # aside (no .previous-carrier-* directory on the edge).
    rot_all_material "$s" "$RECORD/rot-$k-$s-after-refusal.txt"
    rot_all_material "$them" "$RECORD/rot-$k-$them-after-refusal.txt"
    rec "rot-refused-$k-$s-changed-nothing" -- bash -c \
      "cat '$out' | sed 's/\x1b\[[0-9;]*m//g' | grep -E 'GB-[0-9]+' | head -3
       diff '$sb' '$RECORD/rot-$k-$s-after-refusal.txt' && diff '$pb' '$RECORD/rot-$k-$them-after-refusal.txt' || exit 1
       docker exec $HP-$s-edge sh -c 'wg show wg-carry0 2>/dev/null | grep -E \"public key|peer:|latest handshake\"; ls -d /etc/goat-peering-wg/.previous-carrier-* 2>/dev/null && exit 1; exit 0'"
    if [ "$k" = leaves ]; then rot_drop_old_leaf "$s"; fi
    local c kind
    # The side the unit gives no forwarder has no carrier (GB-317): its own carrier checks
    # are NOT APPLICABLE, and the key's checks read the forwarder side's rotation.
    if [ "$k" = carrier ] && [ "$s" != "$NATED" ] && case "$why" in GB-317*) true ;; *) false ;; esac; then
      for c in $(rot_checks "$k" "$ord"); do
        case "$c" in acceptance-*) ;; *-"$ord"|*-"$ord"-ran) mark "key-rotation.$c" "NOT APPLICABLE" "$s has no peering forwarder, so no carrier: \`rotate $them carrier\` answered $why" ;; esac
      done
      say "rotation: $s has no carrier ($why); its carrier checks are NOT APPLICABLE"
      ROT_NA=1
      return 0
    fi
    # Refused, by this build's own word: the refused side's checks and the key's wait for a
    # build that rotates it; the other side runs its own rotate and records its own result.
    ROT_REFUSED="$ROT_REFUSED $k"
    while IFS="$(printf '\t')" read -r c kind; do
      case "$kind" in
        refused) mark "key-rotation.$c" BLOCKED "\`rotate $them $k\` is refused by the goatbuilder under test: $why" ;;
      esac
    done <<EOF_MARKS
$(rot_refused_marks "$k" "$ord")
EOF_MARKS
    say "rotation: $k refused on $s ($why); its checks are BLOCKED, and the next key goes on"
    return 0
  fi
  local f0="$FAILS"
  # Not refused: the refusal's changed-nothing check does not apply to this side's key.
  mark "key-rotation.refused-changed-nothing-$k-$ord" "NOT APPLICABLE" "\`rotate $them $k\` ran on $s: nothing was refused"
  rec "rot-rotate-$k-$s-ran" -- bash -c "tail -30 '$out'; exit $rc"
  [ "$FAILS" = "$f0" ] || rot_die "\`goatbuilder federate rotate $them $k\` failed on $s (exit $rc): $out"
  rot_all_material "$s" "$sa"
  if [ "$k" = signing ]; then
    # Signing: the seed must change here; the partner's keyring is its own check below.
    rec "rot-rotated-$k-$s" -- bash -c \
      "a=\$(grep '^seed ' '$sb'); b=\$(grep '^seed ' '$sa'); echo \"before: \$a\"; echo \"after:  \$b\"; [ -n \"\$a\" ] && [ -n \"\$b\" ] && [ \"\$a\" != \"\$b\" ]"
  else
  rec "rot-rotated-$k-$s" -- bash -c \
    "diff <(sed -n '/^## $k\$/,/^## /p' '$sb') <(sed -n '/^## $k\$/,/^## /p' '$sa') && { echo 'the $k material did not change'; exit 1; } || exit 0"
  fi
  rec "rot-kept-$k-$s" -- python3 - "$sb" "$sa" "$k" <<'PY'
import re, sys
def parts(p):
    out, cur = {}, None
    for l in open(p):
        if l.startswith("## "): cur = l[3:].strip(); out[cur] = []
        elif cur: out[cur].append(l)
    return out
a, b, k = parts(sys.argv[1]), parts(sys.argv[2]), sys.argv[3]
bad = re.compile(r"error|no such|not found|unable|cannot|permission denied|usage:", re.I)
problems = []
for x in a:
    # ca and ca-gap read the same material, our CA's: one rotating changes the other's.
    if x == k or x.split("-")[0] == k.split("-")[0] == "ca": continue
    body = "".join(a[x]).strip()
    if not body or bad.search(body): problems.append(f"{x}: no material read before ({body[:80]!r})")
    elif a.get(x) != b.get(x): problems.append(f"{x}: changed")
print("other keys:", sorted(x for x in a if x != k), "; problems:", problems or "none")
sys.exit(1 if problems else 0)
PY
  rot_all_material "$them" "$pa"
  rec "rot-partner-kept-$k-$s" -- diff "$pb" "$pa"
  if [ "$k" = leaves ]; then
    # The rotate stops at phase 10's operator step. The leaves leg goes on as an operator
    # does: phase 10's admission on this side, the setup's review_and_admit, which places
    # the new core leaf and restarts the router on it; then phases 11 to 13, where phase 12
    # places the new edge and republisher leaves. The partner's edge trusts our CA, which a
    # leaves rotation keeps, so the partner runs nothing. Both steps fall in this side's
    # window. review_and_admit records its own steps through rec, so a failed one fails this.
    rot_admit "rot-admit-leaves-$s" "$s" "$them"
    local lo="$RECORD/rot-from-11-leaves-$s.out" lrc=0
    rot_here "$lo" drive "$s" "$them" "$AVENUE" 11 13 || lrc=$?
    rec "rot-from-11-leaves-$s" -- bash -c "cat '$lo'; exit $lrc"
  fi
  if declare -F "rot_partner_step_$k" >/dev/null; then
    "rot_partner_step_$k" "$s" "$them" "$ord"
  else
    case "$k" in
      # LAB TRIAL (ADR 1229, local only): the partner's step after a transport rotation, as
      # §5 and the K4 row give it: the partner's phase 5 takes our new package once its digest
      # is confirmed (--accept-partner-package, the digest read from our side as on the call),
      # and its phases to 14 run on it; its phase 11 replaces our peer key, and the tunnel
      # comes back. The times bound the tunnel gap: our rotation ends, their step starts, the
      # first handshake after it.
      transport)
        local d t0 pub fp ad
        d="$(docker exec "$(drv_host "$s")" sha256sum "/var/lib/goat-federation/$them/ours.canonical.json" | cut -d' ' -f1)"
        # The lab binds the keyring by hand (lib/engine.sh), so no confirmation 1 is
        # journaled on the partner's side: its phase 5 asks the keys with the package. The
        # values are the ones the call would read: our verifying key and our CA fingerprint,
        # read from our minted CA file, never from the package the partner confirms.
        pub="$(cat "$WORK/$s/keys/signing.pub")"
        fp="$(rot_ca_partner_fps "$s" "$(rot_ca_now "$s")")"
        # Nor is confirmation 2 journaled through the command: the agreement digest is
        # passed too. The agreement carries no WireGuard key, so it is the one held now.
        ad="$(docker exec "$(drv_host "$them")" sha256sum "/var/lib/goat-federation/$s/agreement.json" | cut -d' ' -f1)"
        t0="$(date +%s.%N)"; printf '%s\tpartner-step-start\n' "$t0" >> "$RECORD/rot-$k-$s.times"
        local po="$RECORD/rot-partner-step-$k-$s.out" prc=0
        DRIVE_EXTRA="--accept-partner-package $d --partner-key $pub $fp --agreement-digest $ad" \
          rot_here "$po" drive_x "$them" "$s" "$AVENUE" 5 14 || prc=$?
        rec "rot-partner-step-$k-$s" -- bash -c "cat '$po'; exit $prc"
        # drive_x stops at phase 10's hand-off; phase 11 is where the partner replaces our
        # peer key. It stops at 13: phase 14 through drive has no acceptance surfaces, and
        # the acceptance step below covers 14.
        # rec.py starts its command as a program, where drive and the route's environment
        # are not defined: drive runs here, and rec records its output.
        local fo="$RECORD/rot-partner-step-from-11-$k-$s.out" frc=0; rot_here "$fo" drive "$them" "$s" "$AVENUE" 11 13 || frc=$?; rec "rot-partner-step-from-11-$k-$s" -- bash -c "cat '$fo'; exit $frc"
        printf '%s\tpartner-step-end\n' "$(date +%s.%N)" >> "$RECORD/rot-$k-$s.times"
        rec "rot-tunnel-back-$k-$s" -- bash -c \
          "i=\$(iface '$s' '$them'); for _ in \$(seq 1 30); do t=\$(docker exec $HP-$s-edge wg show \$i latest-handshakes | cut -f2); [ \"\${t:-0}\" -gt '${t0%%.*}' ] 2>/dev/null && break; sleep 2; done
           docker exec $HP-$s-edge wg show \$i latest-handshakes; printf 'first handshake after the partner step began: %s (step began %s)\\n' \"\${t:-none}\" '${t0%%.*}'
           [ \"\${t:-0}\" -gt '${t0%%.*}' ] 2>/dev/null"
        ;;
    esac
  fi
  local ao arc
  for x in "$s" "$them"; do
    ao="$RECORD/rot-acceptance-$k-$x.out"; arc=0
    accept_as "$x" "$(other "$x")" "$AVENUE" > "$ao" 2>&1 || arc=$?
    rec "rot-acceptance-$k-$x" --expect-in "acceptance-counts:" --expect-in "skip=0" --expect-in "fail=0" \
      --expect-not-in "ACCEPTANCE FAILED" --expect-not-in "ACCEPTANCE INCOMPLETE" -- bash -c "cat '$ao'; exit $arc"
  done
  # The ordinary command again, phases 1 to 13 with nothing changed: the resume skips 3, 6
  # and 9 (and the stops at 5 and 10, unchanged since they passed), and nothing rotates.
  # After the leaves leg, which ran phase 10 itself, phase 13 runs (its heading printed,
  # and no skip). After another key the run either runs phase 13 or stops at phase 10's
  # operator step.
  # It stops at 13: phase 14 through drive has no acceptance surfaces, and the acceptance
  # steps above cover 14.
  local ro="$RECORD/rot-rerun-after-$k-$s.out" rrc=0
  rot_here "$ro" drive "$s" "$them" "$AVENUE" 1 13 || rrc=$?
  rec "rot-rerun-after-$k-$s" -- bash -c \
    "tail -40 '$ro'
     [ $rrc = 0 ] || exit $rrc
     for n in 3 6 9; do grep -q \"phase \$n unchanged since it passed\" '$ro' || { echo \"phase \$n was not skipped\"; exit 1; }; done
     if grep -q 'Phase 13 ' '$ro' && ! grep -q 'phase 13 unchanged since it passed' '$ro'; then echo 'phase 13 ran'
     elif [ '$k' != leaves ] && grep -q 'stopped: an operator step.*re-run with --from 11' '$ro'; then echo \"stopped at phase 10's operator step\"
     else echo 'phase 13 did not run'; exit 1; fi
     ! grep -qF -- '--rotate' '$ro' || { echo 'the ordinary command rotated something'; exit 1; }"
}

# The far edge's address on side $1's link to $2: the partner's host in the agreement's link
# subnet, as pair.sh's wrong-CA handshake reaches it.
rot_far_edge() { # $1 side, $2 partner: from the agreement on the side's driver host
  docker exec "$(drv_host "$1")" cat "/var/lib/goat-federation/$2/agreement.json" \
    | python3 -c 'import json,sys,ipaddress as i; ag=json.load(sys.stdin); h=list(i.ip_network(ag["transport"]["link_subnet"])); ps=[p["sovereign_id"] for p in ag["parties"]]; print(h[ps.index(sys.argv[1])])' "$2"
}

# §6 old-retired-leaves needs the old leaf after the rotation, and goatbuilder removes the old
# pairs once the new ones are installed: side $1's peering-outward pair is kept on its edge,
# owner-only, before the side rotates.
rot_keep_old_leaf() { # $1 side
  local s="$1" w; w="/var/lib/goat-federation/$(other "$s")/pki"
  docker exec "$HP-$s-edge" sh -c "umask 077; cp $w/peering-outward.pem /root/rot-old-leaf-$s.pem && cp $w/peering-outward-key.pem /root/rot-old-leaf-$s-key.pem" \
    || rot_die "rotation.sh: could not keep $s's old peering leaf before its rotation"
}

# The kept old leaf is still valid at the far edge until its notAfter, so it leaves the edge
# as soon as its session is read, on a refused rotation, and at the unit's exit by any path.
rot_drop_old_leaf() { # $1 side
  docker exec "$HP-$1-edge" rm -f "/root/rot-old-leaf-$1.pem" "/root/rot-old-leaf-$1-key.pem" >/dev/null 2>&1 || true
}
# The EXIT trap runs final (after rot_die and a signal too); it tears the lab down unless
# --keep, so a kept environment would hold the old key without this.
if declare -F final >/dev/null; then eval "$(declare -f final | sed '1s/^final /rot_final_before /')"; else rot_final_before() { :; }; fi
final() {
  local s; for s in ${NATED-} ${PARTNER-}; do rot_drop_old_leaf "$s"; done
  rot_final_before
}

# The verdict on one side's session presenting its old leaf ($1 the s_client log, $2 the old
# leaf's serial, $3 the installed leaf's serial, $4 the old leaf's notAfter and $5 now, both
# in seconds since the epoch). The design states the old leaf still authenticates until its
# notAfter (§3, "Retiring the old material"), so the far edge accepting it is the pass, and the
# seconds left are the exposure recorded.
rot_old_leaf_verdict() {
  local log="$1" old="$2" new="$3" end="$4" now="$5"
  local pat='alert (unknown ca|bad certificate|certificate unknown|certificate required|certificate revoked|certificate expired|decrypt error|handshake failure)'
  [ -n "$old" ] && [ -n "$new" ] || { echo "no serial was read"; return 1; }
  [ "$old" != "$new" ] || { echo "the installed leaf is still the old one ($old): nothing rotated"; return 1; }
  [ -n "$end" ] && [ -n "$now" ] || { echo "the old leaf's notAfter was not read"; return 1; }
  grep -q 'CONNECTED' "$log" || { echo "the session did not reach the far edge"; return 1; }
  ! grep -qiE "$pat" "$log" || { echo "the far edge refused the old leaf: $(grep -iE "$pat" "$log" | head -1)"; return 1; }
  [ "$end" -gt "$now" ] || { echo "the old leaf's notAfter has passed"; return 1; }
  echo "old leaf $old still authenticates beside the installed $new; exposure $((end - now)) s, until notAfter"
}

# What a key's rotation retires, once both sides have rotated it (§6 old-retired-<key>).
rot_retired() { # $1 key
  local k="$1" s them old
  case " $ROT_REFUSED " in
    *" $k "*) if [ "$k" = leaves ]; then rot_drop_old_leaf "$NATED"; rot_drop_old_leaf "$PARTNER"; fi; return 0 ;;
  esac
  case "$k" in
    transport)
      for s in "$NATED" "$PARTNER"; do them="$(other "$s")"
        old="$(sed -n '/^## transport$/,/^## /p' "$(rot_snap "$k" "$s" "$s" before)" | grep -vE '^## ' | head -1)"
        printf '%s %s\n' "$s" "$old" >> "$RECORD/rot-$k-old-keys.txt"
      done
      rec "rot-old-retired-$k" -- bash -c \
        "while read -r s old; do them=\$(other \$s); p=\$(docker exec $HP-\$them-edge wg show \$(iface \$them \$s) peers) || { echo \"could not read \$them's peers\"; exit 1; }
           [ -n \"\$old\" ] || { echo \"no old key was read for \$s\"; exit 1; }
           ! printf '%s\\n' \"\$p\" | grep -qxF \"\$old\" || { echo \"\$them still holds \$s's old key\"; exit 1; }; done < '$RECORD/rot-$k-old-keys.txt'; echo 'no old key in a peer list'" ;;
    carrier)
      old="$(sed -n '/^## carrier$/,/^## /p' "$(rot_snap "$k" "$NATED" "$NATED" before)" | grep -vE '^## ' | head -1)"
      rec "rot-old-retired-$k" -- bash -c \
        "p=\$(docker exec $FWD_HOST wg show wg-carry0 peers) || { echo 'could not read the forwarder peers'; exit 1; }
         [ -n '$old' ] || { echo 'no old carrier key was read'; exit 1; }
         ! printf '%s\\n' \"\$p\" | grep -qxF '$old' || { echo 'the forwarder still holds the old carrier key'; exit 1; }; echo 'the old carrier key is in no peer list on the forwarder'" ;;
    ca|ca-gap) rot_ca_old_retired "$k" ;;
    leaves)
      # Each side presents its kept old leaf to the far edge, the handshake pair.sh's wrong-CA
      # control uses (the client stays open a few seconds: under TLS 1.3 a refused client
      # certificate draws its alert after the handshake). The exposure goes to its own file.
      local far w log end now ser_old ser_new rc=0 v
      : > "$RECORD/rot-leaves-exposure.txt"
      for s in "$NATED" "$PARTNER"; do them="$(other "$s")"; w="/var/lib/goat-federation/$them/pki"
        far="$(rot_far_edge "$s" "$them")"; log="$RECORD/rot-leaves-old-leaf-$s.log"
        docker exec "$HP-$s-edge" bash -c "(sleep 4) | timeout 15 openssl s_client -connect $far:7448 -CAfile $w/partner-ca.pem -cert /root/rot-old-leaf-$s.pem -key /root/rot-old-leaf-$s-key.pem" > "$log.full" 2>&1 || true
        # Only the lines the verdict reads are kept: the transcript holds the session's tickets.
        grep -E 'CONNECTED|alert' "$log.full" > "$log" || true; rm -f "$log.full"
        ser_old="$(docker exec "$HP-$s-edge" openssl x509 -in "/root/rot-old-leaf-$s.pem" -noout -serial 2>/dev/null || true)"
        ser_new="$(docker exec "$HP-$s-edge" openssl x509 -in "$w/peering-outward.pem" -noout -serial 2>/dev/null || true)"
        end="$(docker exec "$HP-$s-edge" openssl x509 -in "/root/rot-old-leaf-$s.pem" -noout -enddate 2>/dev/null | sed 's/^notAfter=//' || true)"
        rot_drop_old_leaf "$s"
        end="$(python3 -c 'import sys, calendar, time; print(calendar.timegm(time.strptime(" ".join(sys.argv[1].split()), "%b %d %H:%M:%S %Y GMT")))' "$end" 2>/dev/null || true)"
        now="$(date -u +%s)"
        v="$(rot_old_leaf_verdict "$log" "$ser_old" "$ser_new" "$end" "$now")" || rc=1
        printf '%s %s\n' "$s" "$v" >> "$RECORD/rot-leaves-exposure.txt"
      done
      rec "rot-old-retired-$k" -- bash -c \
        "cat '$RECORD/rot-leaves-exposure.txt'; for s in $NATED $PARTNER; do echo \"## \$s\"; grep -E 'CONNECTED|alert' '$RECORD/rot-leaves-old-leaf-'\$s'.log' | head -5; done; exit $rc" ;;
  esac
}

# Both confirmations journaled on one side, as a call would leave them: phases 5 and 6 with
# the partner's verifying key, the partner's CA fingerprint read from its minted CA file (never
# from the package phase 5 confirms), and our
# agreement's digest, the values the partner's step after a transport rotation passes. The
# lab binds the keyring by hand, so without this the side that rotates transport first has
# none, and its rotate and the ordinary command after it stop at phase 5 for the call.
rot_confirmed() { # $1 side
  local s="$1" them pub fp ad; them="$(other "$s")"
  pub="$(cat "$WORK/$them/keys/signing.pub")"
  fp="$(rot_ca_partner_fps "$them" "$(rot_ca_now "$them")")"
  ad="$(docker exec "$(drv_host "$s")" sha256sum "/var/lib/goat-federation/$them/agreement.json" | cut -d' ' -f1)"
  local co="$RECORD/rot-confirmed-$s.out" crc=0
  DRIVE_EXTRA="--partner-key $pub $fp --agreement-digest $ad" \
    rot_here "$co" drive_x "$s" "$them" "$AVENUE" 5 6 || crc=$?
  rec "rot-confirmed-$s" -- bash -c "cat '$co'; exit $crc"
}

# The peering comes up by goatbuilder's own route, whose cores start from the lab's seed
# config; the first role admission renders the core's config for the first time (its
# sovereign peerings and ACL) and restarts the router. That restart is the setup's: each core
# is admitted through the role once here, before the flows start, so no key's window has it.
rot_cores_by_role() {
  local s
  for s in "$NATED" "$PARTNER"; do
    rec "rot-core-by-role-$s" -- bash -c "FAILS=0; review_and_admit '$s' '$(other "$s")' '$N-rot'; [ \"\$FAILS\" = 0 ]"
  done
}

# Each key's setup before the peering is stood up (rot_setup_<key>: ca asks for package v2).
rot_setup_keys() {
  local k
  for k in $ROT_KEYS; do if declare -F "rot_setup_$k" >/dev/null; then "rot_setup_$k"; fi; done
}

unit_main() {
  rot_setup_keys
  rot_peering_up
  rot_confirmed "$NATED"; rot_confirmed "$PARTNER"
  rot_cores_by_role
  say "rotation: a flow each way for the whole scenario, then each key in turn on each side"
  flow_start "$NATED" "$PARTNER" a2b reader
  flow_start "$PARTNER" "$NATED" b2a reader
  local k s
  for k in $ROT_KEYS; do
    printf '%s\tstart\n' "$(date +%s.%N)" >> "$RECORD/rot-$k.window"
    rot_key_round "$k"
    printf '%s\tend\n' "$(date +%s.%N)" >> "$RECORD/rot-$k.window"
    rot_retired "$k"
  done
  mark "key-rotation.spire-ca-rotation" BLOCKED "the forced SPIRE CA rotation (localauthority x509 prepare, then activate, then a phase 13 rerun) is not driven by the harness yet"
  sleep 20 # values after the last rotation, before the flows stop
  flow_stop a2b; flow_stop b2a
  { flow_report a2b; flow_report b2a; } > "$RECORD/rot-samples.json"
  # Decidable now: data resumes. Values are stored inside and after every rotation's window,
  # and the last five of each flow are stored.
  # The keys rotated, without those this build refused: a refused key has no step to measure.
  local rotated="" r
  for r in $ROT_KEYS; do case " $ROT_REFUSED " in *" $r "*) ;; *) rotated="$rotated $r" ;; esac; done
  # shellcheck disable=SC2086
  rec "rot-samples-resume" -- python3 - "$RECORD" $rotated <<'PY'
import json, os, sys
d, keys = sys.argv[1], sys.argv[2:]
def rows(l): return [r.rstrip("\n").split("\t") for r in open(os.path.join(d, f"flow-{l}.read")) if r.strip()]
def window(k):
    t = [float(r.split("\t")[0]) for r in open(os.path.join(d, f"rot-{k}.window")) if r.strip()]
    return min(t), max(t)
bad = []
for l in ("a2b", "b2a"):
    rs = rows(l); ok = [r[3] == "stored" for r in rs]; t = [float(r[0]) for r in rs]
    if len(ok) < 5 or not all(ok[-5:]): bad.append(f"{l}: the last five values are not all stored")
    for k in keys:
        lo, hi = window(k)
        inside = [o for o, x in zip(ok, t) if lo <= x <= hi]; after = [o for o, x in zip(ok, t) if x > hi]
        if not any(inside): bad.append(f"{l}: nothing stored during the {k} rotation")
        if not any(after): bad.append(f"{l}: nothing stored after the {k} rotation")
print(open(os.path.join(d, "rot-samples.json")).read().strip()); print("problems:", bad or "none")
sys.exit(1 if bad else 0)
PY
  # Per key, at both readers: no number missing across the step. Leaves, carrier and
  # transport restart what carries the flow, so each rotating side may have at most one
  # gap of at most 60 s inside its window, and nothing is lost outside it.
  local f0="$FAILS" judged=0
  for k in $ROT_KEYS; do
    case " $ROT_REFUSED " in *" $k "*) continue ;; esac
    judged=$((judged + 1))
    local rots
    rots="$(awk -F'\t' '$2 == "side-start" { a[$3] = $1 } $2 == "side-end" && ($3 in a) { printf "--rotation %s %s ", a[$3], $1 }' "$RECORD/rot-$k.window")"
    rec "rot-samples-$k" -- bash -c \
      "lo=\$(cut -f1 '$RECORD/rot-$k.window' | sort -n | head -1); hi=\$(cut -f1 '$RECORD/rot-$k.window' | sort -n | tail -1)
       python3 '$HERE/lib/samples.py' check --from \$lo --to \$hi $(case "$k" in leaves|transport|carrier|ca|ca-gap|ca-distrust) echo --gap ;; esac) $rots \
         --sent '$RECORD/flow-a2b.sent' --arrived '$RECORD/flow-a2b.arrived' --sent '$RECORD/flow-b2a.sent' --arrived '$RECORD/flow-b2a.arrived'"
  done
  # How much a flow may lose across a rotation, the operator's criterion (4 Dec, rows B3 and
  # B4): each rotating side may have at most one gap in delivery of at most 60 s, and nothing
  # is lost outside it; samples.py check --gap judges exactly that in each rot-samples-<key> row.
  rec "rot-samples-loss" -- bash -c \
    "echo 'at most one gap of at most 60 s per rotating side, nothing lost outside it: $judged keys judged, $((FAILS - f0)) failed (rot-samples-<key>)'; [ $judged -gt 0 ] && [ $((FAILS - f0)) = 0 ]"
  rec "rot-no-pending" -- bash -c "for s in $NATED $PARTNER; do o=\$(docker exec \$(drv_host \$s) find /var/lib/goat-federation -name .rotation-pending) || { echo \"could not search \$s\"; exit 1; }; [ -z \"\$o\" ] || { echo \"\$o\"; exit 1; }; done; echo none"
}

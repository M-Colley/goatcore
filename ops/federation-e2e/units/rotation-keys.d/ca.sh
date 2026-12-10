# shellcheck shell=bash
# units/rotation-keys.d/ca.sh — our CA's rotation in the key-rotation scenario (ADR 1242,
# docs/design/federation-key-rotation.md §4 and §6), read by units/rotation.sh.
#
# Two keys. `ca` rotates each side's CA without a gap, in the stages goatbuilder runs:
#   announce  `rotate <partner> ca announce --next-ca <pem>`, which stops at phase 5's
#             operator step; the partner confirms our new package, naming both CAs, and
#             composes; each side confirms the agreement with the digest of the other's; the
#             partner admits; we carry on with the same announce from phase 7, admit and run
#             phases 11 to 13; strict acceptance on both sides.
#   switch    the site's core router trusts the next CA beside the current one first; then
#             `rotate <partner> ca switch`, admission and phases 11 to 13, where our leaves
#             move to the next CA; acceptance on both sides. The partner already trusts both.
#   retire    the site's CA as goatbuilder reads it moves to the next CA (setup, not a stage):
#             the CA certificate the drive names (FED_CA_CERT), the operator's profile
#             certificate re-issued under it and the context's roots, so the profile derives
#             it; then
#             `rotate <partner> ca retire`, which stops at phase 5; the partner confirms our
#             package naming the next CA alone, the agreement is confirmed both ways and the
#             partner admits it; we carry on with the plain run's phases 7 to 9, admit and run
#             phases 11 to 13.
# `ca-gap` is the gap rotation of a CA that may be compromised: the site's CA as goatbuilder
# reads it moves to a new CA first (the same setup), then `rotate <partner> ca gap --compromised --next-ca <pem>` runs to phase 5's stop,
# the partner takes our package naming the new CA alone, the agreement is confirmed both ways,
# and the same gap again from phase 7 re-issues our leaves; admission and phases 11 to 13 follow.
#
# The lab mints each new CA as the setup mints the first (lib/engine.sh gen_sovereign), with
# the operator's profile certificate re-issued under it, under $WORK/<side>/keys with its own
# name: the driver host mounts that folder read-only at /etc/fed-e2e, so it shows there with no
# copy. The setup's ca.pem and ca-key.pem are never written. The drive names its own CA pair,
# keys/ca-current.pem and keys/ca-current-key.pem (FE2E_CA_FILE, made by gen_sovereign from the
# setup's CA), as FED_CA_CERT and FED_CA_KEY; from the announce on the key of that pair is the
# next CA's (announce checks the key it reaches signs for the next CA, and the switch signs
# with it), and the certificate moves with the site's CA as goatbuilder reads it.
#
# `ca-distrust` is the partner distrusting a CA of ours (`rotate <partner> ca distrust
# --fingerprint <sha256>`, federation-key-rotation.md §4): our side announces a next CA as `ca`
# does and the partner takes it; then, while our leaves are still on our current CA, the
# partner distrusts the announced one. Its record names the CA in partner_retired, its file of
# our CAs and its edge's drop it, and the data keeps flowing (no gap is allowed). Its phase 5
# then refuses our package that still names the CA (GB-319). Our side announces another CA,
# which the partner takes, so the peering ends on a package the partner accepts.

ROT_CA_DIR=/etc/fed-e2e
# rot_ca_fp, rot_ca_now and rot_ca_partner_fps are units/rotation.sh's: every phase 5 the
# unit drives reads our CA fingerprints from the minted CA files through them.

# The fingerprints of the certificates in a PEM file read on stdin, sorted, comma-joined.
rot_ca_fps() {
  python3 -c '
import hashlib, re, ssl, sys
t = sys.stdin.read()
pems = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", t, re.S)
print(",".join(sorted("sha256:" + hashlib.sha256(ssl.PEM_cert_to_DER_cert(p)).hexdigest() for p in pems)) or "none")'
}
export -f rot_ca_fps

# Every other key's material is unchanged across stage $2 of side $1 (rot_one's kept compare
# brackets the announce; switch and retire run after it). The leaves change at switch, which
# re-issues them, and are left out there. $3 the material before the stage.
rot_ca_kept() { # $1 side, $2 stage, $3 before
  local s="$1" t="$2" b="$3" a="$RECORD/rot-ca-$2-$1-after.txt"
  rot_all_material "$s" "$a"
  rec "rot-ca-kept-$t-$s" -- python3 - "$b" "$a" "$t" <<'PY'
import sys
def parts(p):
    out, cur = {}, None
    for l in open(p):
        if l.startswith("## "): cur = l[3:].strip(); out[cur] = []
        elif cur: out[cur].append(l)
    return out
a, b, t = parts(sys.argv[1]), parts(sys.argv[2]), sys.argv[3]
skip = {x for x in a if x.split("-")[0] == "ca"} | ({"leaves"} if t == "switch" else set())
problems = [f"{x}: changed" for x in a if x not in skip and a[x] != b.get(x)]
problems += [f"{x}: no material read" for x in a if x not in skip and not "".join(a[x]).strip()]
compared = sorted(x for x in a if x not in skip)
if not compared:
    problems.append("compared is not empty: no key's material was read before the stage")
print("compared:", compared, "; problems:", problems or "none")
sys.exit(1 if problems else 0)
PY
}

# Our CA rotation record of side $1's peering, as JSON, or nothing while there is none
# (<deploy.state_dir>/<site>-ca/<partner>-ca-rotation.json; the lab's state lives under /root/.goat).
rot_ca_record() { # $1 side
  docker exec "$(drv_host "$1")" sh -c "f=\$(find /root/.goat /opt/goat -path '*-ca/$(other "$1")-ca-rotation.json' 2>/dev/null | head -1); [ -z \"\$f\" ] || cat \"\$f\""
}
export -f rot_ca_record

# What a CA rotation changes on side $1, as the key's checks compare it: the record's stage,
# current, next and compromise; the CAs our edge's CA file holds; the CAs our package names.
rot_ca_material() { # $1 side
  local s="$1" them h w; them="$(other "$s")"; h="$(drv_host "$s")"; w="/var/lib/goat-federation/$them"
  printf 'record %s\n' "$(rot_ca_record "$s" | python3 -c '
import json, sys
t = sys.stdin.read().strip()
r = json.loads(t) if t else {}
print(r.get("stage", "none"), r.get("current", "-"), r.get("next", "-"), "compromised" if r.get("compromised") else "-")')"
  printf 'our-ca %s\n' "$(docker exec "$h" cat "$w/pki/our-ca.pem" 2>/dev/null | rot_ca_fps)"
  printf 'package %s\n' "$(docker exec "$h" cat "$w/ours.canonical.json" 2>/dev/null | python3 -c '
import json, sys
try:
    i = json.load(sys.stdin)["identity"]
except Exception:
    i = {}
print(i.get("ca_fingerprint", "-"), i.get("ca_fingerprint_next", "-"))')"
}
export -f rot_ca_material

# The judge of the CA checks. `set <pem> <fp>...`: the file holds exactly these CAs.
# `record <json> <stage> [current=<fp>] [next=<fp>|next=] [compromised] [retired=<fp>]`: the
# record is at that stage with those values.
rot_ca_judge() {
  python3 - "$@" <<'PY'
import hashlib, json, re, ssl, sys
mode, path, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
if mode == "set":
    t = open(path).read()
    got = sorted("sha256:" + hashlib.sha256(ssl.PEM_cert_to_DER_cert(p)).hexdigest()
                 for p in re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", t, re.S))
    want = sorted(rest)
    print("holds:", got); print("want: ", want)
    sys.exit(0 if got == want else 1)
t = open(path).read().strip()
if not t:
    print("no CA rotation record"); sys.exit(1)
r = json.loads(t)
print(json.dumps({k: r.get(k) for k in ("stage", "current", "next", "compromised", "retired", "partner_retired", "since")}))
bad = []
def norm(f): return f.lower().removeprefix("sha256:").replace(":", "")
if rest[0] != "*" and r.get("stage") != rest[0]:
    bad.append(f"stage {r.get('stage')!r}, want {rest[0]!r}")
for c in rest[1:]:
    k, _, v = c.partition("=")
    if k == "compromised":
        if r.get("compromised") is not True: bad.append("not marked compromised")
    elif k == "retired":
        if v not in r.get("retired", []): bad.append(f"{v} not retired")
    elif k == "partner_retired":
        if norm(v) not in [norm(d.get("fingerprint", "")) for d in r.get("partner_retired", [])]: bad.append(f"{v} not in partner_retired")
    elif (r.get(k) or "") != v:
        bad.append(f"{k} {r.get(k)!r}, want {v!r}")
print("problems:", bad or "none")
sys.exit(1 if bad else 0)
PY
}
export -f rot_ca_judge

# A new CA for side $1 named $2, minted as the setup mints the first, valid long enough to
# outlive the agreement's term and the leaves it signs, with the operator's profile
# certificate re-issued under it; the certificate goes to the side's driver host.
rot_ca_mint() { # $1 side, $2 name
  local s="$1" n="$2" d="$WORK/$1/keys"
  if ! { openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
      -keyout "$d/$n-key.pem" -out "$d/$n.pem" -days 400 -subj "/O=$s/OU=offline-ca/CN=$s Root CA $n" 2>/dev/null \
    && openssl x509 -req -in "$d/profile.csr" -CA "$d/$n.pem" -CAkey "$d/$n-key.pem" \
      -CAcreateserial -out "$d/profile-$n.pem" -days 30 -extfile "$d/profile.ext" 2>/dev/null; }; then
    rot_die "ca.sh: could not mint $s's CA $n"
  fi
  # 0644: the mount shows the key to the driver's root as this host's file mode allows.
  chmod 0644 "$d/$n.pem" "$d/profile-$n.pem" "$d/$n-key.pem"
}

# From here on the drive's CA key (FED_CA_KEY, keys/<FE2E_CA_FILE>-key.pem) is CA $2's.
rot_ca_key_to() { # $1 side, $2 name
  cp "$WORK/$1/keys/$2-key.pem" "$WORK/$1/keys/$FE2E_CA_FILE-key.pem" \
    || rot_die "ca.sh: could not make $1's key of CA $2 the drive's CA key"
}

# The site's core router trusts these CAs (the CA root the core role reads, committed as the
# setup commits it, or the hand-run router's file); the next admission's deploy loads them.
rot_ca_core_roots() { # $1 side, $2... CA names
  local s="$1" f="$WORK/$1/keys/core-roots.pem" n; shift
  : > "$f"; for n in "$@"; do cat "$WORK/$s/keys/$n.pem" >> "$f"; done
  if [ "$FE2E_CORE" = role ]; then
    core_declare "$s" "ops/enrollment/ca/$s/root-cert.pem" "$f" "$s: the site's CA roots are $*"
  else
    docker cp -q "$f" "$HP-$s-core:$(core_ca "$s")" || rot_die "ca.sh: could not place $s's core CA roots"
  fi
}

# Setup, not a goatbuilder stage: the site's CA as goatbuilder reads it moves to $2. The CA
# certificate the drive names (FED_CA_CERT) is $2's, the goat profile holds the operator's
# certificate re-issued under it, and the context's roots are $2 first and then any CA named
# after it, so the profile derives $2. The core router's own leaf is not re-issued here
# (admission places the one phase 8 minted). The step $3 checks the placement.
rot_ca_as_goatbuilder_reads() { # $1 side, $2 new CA name, $3 step, $4... other CAs the bundle keeps
  local s="$1" n="$2" step="$3" h p d; shift 3; h="$(drv_host "$s")"; d="$WORK/$s/keys"
  p="/root/.goat/contexts/$(ctx_of "$s" "$(other "$s")")"
  cat "$d/$n.pem" > "$d/ca-roots-$n.pem"
  local o; for o in "$@"; do cat "$d/$o.pem" >> "$d/ca-roots-$n.pem"; done
  # The drive's CA certificate (keys/<FE2E_CA_FILE>.pem) is written here; the profile and the
  # roots go into the context from the mount's own files.
  if ! { cp "$d/$n.pem" "$d/$FE2E_CA_FILE.pem" && chmod 0644 "$d/ca-roots-$n.pem" \
    && host_exec "$h" install -m 0644 "$ROT_CA_DIR/profile-$n.pem" "$p/mtls.cert.pem" \
    && host_exec "$h" install -m 0644 "$ROT_CA_DIR/ca-roots-$n.pem" "$p/ca-roots.pem"; }; then
    rot_die "ca.sh: could not move the site's CA as goatbuilder reads it on $s to $n"
  fi
  echo "$n" > "$d/ca-now"
  rec "$step" -- bash -c "docker exec '$h' sh -c 'openssl verify -CAfile $ROT_CA_DIR/$FE2E_CA_FILE.pem $p/mtls.cert.pem && openssl x509 -in $p/mtls.cert.pem -noout -issuer'
    printf 'the CA the drive names: %s, want %s\n' \"\$(docker exec '$h' cat $ROT_CA_DIR/$FE2E_CA_FILE.pem | rot_ca_fps)\" '$(rot_ca_fp "$d/$n.pem")'
    [ \"\$(docker exec '$h' cat $ROT_CA_DIR/$FE2E_CA_FILE.pem | rot_ca_fps)\" = '$(rot_ca_fp "$d/$n.pem")' ]"
}

# One stage on side $1: `rotate <partner> <words>`, recorded as step $4; a stage that fails
# stops the unit.
rot_ca_stage() { # $1 side, $2 partner, $3 the words after `rotate <partner>`, $4 step
  local s="$1" them="$2" words="$3" step="$4" o="$RECORD/$4.out" rc=0 rk ra
  read -r rk ra <<EOF_WORDS
$words
EOF_WORDS
  ROT_KEY="$rk" ROT_ARGS="$ra" drive_rotate "$s" "$them" goatbuilder 0 0 > "$o" 2>&1 || rc=$?
  rec "$step" -- bash -c "tail -30 '$o'; exit $rc"
  [ "$rc" = 0 ] || rot_die "\`goatbuilder federate rotate $them $words\` failed on $s (exit $rc): $o"
}

# The record's stage on side $1, as step $2 (the judge's record arguments follow).
rot_ca_record_is() { # $1 side, $2 step, $3... rot_ca_judge record arguments
  local s="$1" step="$2" f="$RECORD/$2.json"; shift 2
  rot_ca_record "$s" > "$f" 2>&1 || true
  rec "$step" -- bash -c "rot_ca_judge record '$f' $*"
}

# Side $1's edge CA file (phase 8's our-ca.pem, which phases 11 to 13 install) holds exactly
# the CAs named, as step $2.
rot_ca_file_is() { # $1 side, $2 step, $3... CA names
  local s="$1" step="$2" f="$RECORD/$2.pem" want="" n; shift 2
  docker cp -q "$(drv_host "$s"):/var/lib/goat-federation/$(other "$s")/pki/our-ca.pem" "$f" 2>/dev/null || : > "$f"
  for n in "$@"; do want="$want $(rot_ca_fp "$WORK/$s/keys/$n.pem")"; done
  rec "$step" -- bash -c "rot_ca_judge set '$f' $want"
}

# Every leaf of side $1's peering (the edge's and the republisher's) is issued by CA $3, as step $2.
rot_ca_leaves_under() { # $1 side, $2 step, $3 CA name
  local s="$1" step="$2" n="$3"
  rec "$step" -- bash -c "docker exec '$(drv_host "$s")' sh -c 'n=0; for f in /var/lib/goat-federation/$(other "$s")/pki/peering-*.pem /var/lib/goat-federation/$(other "$s")/pki/republisher.pem; do case \$f in *-key.pem) continue ;; esac; [ -f \$f ] || continue; openssl verify -CAfile $ROT_CA_DIR/$n.pem \$f || exit 1; n=\$((n + 1)); done; echo \"\$n leaves issued by $n\"; [ \$n -gt 0 ]'"
}

# Strict acceptance from both sides after a stage, as step rot-acceptance-ca-<stage>-<side>.
rot_ca_accept() { # $1 side, $2 partner, $3 stage
  local x ao arc
  for x in "$1" "$2"; do
    ao="$RECORD/rot-acceptance-ca-$3-$x.out"; arc=0
    accept_as "$x" "$(other "$x")" "$AVENUE" > "$ao" 2>&1 || arc=$?
    rec "rot-acceptance-ca-$3-$x" --expect-in "acceptance-counts:" --expect-in "skip=0" --expect-in "fail=0" \
      --expect-not-in "ACCEPTANCE FAILED" --expect-not-in "ACCEPTANCE INCOMPLETE" -- bash -c "cat '$ao'; exit $arc"
  done
}

# The partner takes our new package after stage $3, which re-ran phase 3 and stopped at phase
# 5's operator step (exit 0) before our phase 6, and the two sides compare the new agreement's
# digest as operators do on the call, each read from the other side's agreement, never from
# the agreement it confirms:
#   1. the partner's phase 5 confirms the package it fetched by our copy's digest, with our
#      verifying key and one fingerprint per CA we read aloud ($4..., the CA files the lab
#      minted); its phase 6 composes the new agreement and stops for the digest;
#   2. our phase 6 composes the same agreement and compares it with the digest of the
#      partner's (`--agreement-digest` is a flag of the plain run, not of `rotate`);
#   3. the partner's phase 6 compares its agreement with the digest of ours, and its phases
#      run on to phase 10's stop.
# Then the partner's admission (the setup's review_and_admit, which installs the CA set phase 5
# placed) and its phases 11 to 13. Every admission here is followed by phases 11 to 13, so it owes the
# core's restart to phase 12's joint restart (ROT_ADMIT_OWED=1). Our side carries on from phase 7 (rot_ca_ours_on).
rot_ca_partner_takes() { # $1 rotating side, $2 partner, $3 stage, $4... our CA names
  local s="$1" them="$2" t="$3" h w d pub fps ad o rc=0; shift 3
  h="$(drv_host "$s")"; w="/var/lib/goat-federation/$them"
  d="$(docker exec "$h" sha256sum "$w/ours.canonical.json" | cut -d' ' -f1)"
  pub="$(cat "$WORK/$s/keys/signing.pub")"
  fps="$(rot_ca_partner_fps "$s" "$@")"
  o="$RECORD/rot-ca-partner-composes-$t-$s.out"
  DRIVE_EXTRA="--accept-partner-package $d --partner-key $pub $fps" \
    rot_here "$o" drive_x "$them" "$s" "$AVENUE" 5 6 || rc=$?
  rec "rot-ca-partner-composes-$t-$s" -- bash -c "cat '$o'; exit $rc"
  ad="$(docker exec "$(drv_host "$them")" sha256sum "/var/lib/goat-federation/$s/agreement.json" | cut -d' ' -f1)"
  o="$RECORD/rot-ca-confirm-$t-$s.out"; rc=0
  DRIVE_EXTRA="--agreement-digest $ad" rot_here "$o" drive_x "$s" "$them" "$AVENUE" 6 6 || rc=$?
  rec "rot-ca-confirm-$t-$s" -- bash -c "cat '$o'; exit $rc"
  ad="$(docker exec "$h" sha256sum "$w/agreement.json" | cut -d' ' -f1)"
  o="$RECORD/rot-ca-partner-step-$t-$s.out"; rc=0
  DRIVE_EXTRA="--agreement-digest $ad" rot_here "$o" drive_x "$them" "$s" "$AVENUE" 6 14 || rc=$?
  rec "rot-ca-partner-step-$t-$s" -- bash -c "cat '$o'; exit $rc"
  ROT_ADMIT_OWED=1 rot_admit "rot-ca-partner-admit-$t-$s" "$them" "$s"
  # ROT_CA_PARTNER_FROM_11=0: the caller runs the partner's phases 11 to 13 (rot_ca_both_from_11).
  [ "${ROT_CA_PARTNER_FROM_11:-1}" = 1 ] || return 0
  o="$RECORD/rot-ca-partner-from-11-$t-$s.out"; rc=0
  rot_here "$o" drive "$them" "$s" "$AVENUE" 11 13 || rc=$?
  rec "rot-ca-partner-from-11-$t-$s" -- bash -c "cat '$o'; exit $rc"
}

# After a gap's partner step, both sides move at once. Our admission runs first: its core
# restart starts the gap (our edge reaches the core again only once it restarts with leaves
# under the new CA, in our phase 12). Then the partner's phases 11 to 13 (its edge drops our old
# CA) run in the background while ours run, so the partner's restart falls inside that one gap.
# One after the other, the gap was the sum of the three runs. Nothing between the background
# start and the wait can stop the unit, and both runs are recorded after the wait, from this
# shell, so the step records are written one at a time.
rot_ca_both_from_11() { # $1 side, $2 partner, $3 stage
  local s="$1" them="$2" t="$3" o op prc=0 rc=0 pid
  ROT_ADMIT_OWED=1 rot_admit "rot-ca-admit-$t-$s" "$s" "$them"
  op="$RECORD/rot-ca-partner-from-11-$t-$s.out"; o="$RECORD/rot-ca-from-11-$t-$s.out"
  ( rc=0; rot_here "$op" drive "$them" "$s" "$AVENUE" 11 13 || rc=$?; echo "$rc" > "$op.rc" ) &
  pid=$!
  rot_here "$o" drive "$s" "$them" "$AVENUE" 11 13 || rc=$?
  wait "$pid" || true
  prc="$(cat "$op.rc" 2>/dev/null || echo 1)"
  rec "rot-ca-partner-from-11-$t-$s" -- bash -c "cat '$op'; exit $prc"
  rec "rot-ca-from-11-$t-$s" -- bash -c "cat '$o'; exit $rc"
}

# Our side goes on after stage $3: with $4, the command the stage's stop names carries on from
# phase 7, after rot_ca_partner_takes confirmed our phase 6: "plain" is the plain run's phases
# 7 to 9 (retire's), other words the same `rotate <partner>` stage from phase 7 (announce's,
# and the gap's, whose phase 8 re-issues our leaves), which stops at phase 10. Then admission
# and phases 11 to 13, as the leaves leg does.
rot_ca_ours_on() { # $1 side, $2 partner, $3 stage, [$4 plain | the words after `rotate <partner>`]
  local s="$1" them="$2" t="$3" o rc=0
  case "${4:-}" in
    "") ;;
    plain)
      o="$RECORD/rot-ca-on-$t-$s.out"
      rot_here "$o" drive "$s" "$them" "$AVENUE" 7 9 || rc=$?
      rec "rot-ca-on-$t-$s" -- bash -c "cat '$o'; exit $rc"
      rc=0 ;;
    *) rot_ca_stage "$s" "$them" "$4 --from 7" "rot-ca-on-$t-$s" ;;
  esac
  ROT_ADMIT_OWED=1 rot_admit "rot-ca-admit-$t-$s" "$s" "$them"
  o="$RECORD/rot-ca-from-11-$t-$s.out"; rc=0
  rot_here "$o" drive "$s" "$them" "$AVENUE" 11 13 || rc=$?
  rec "rot-ca-from-11-$t-$s" -- bash -c "cat '$o'; exit $rc"
}

# Both sides' peerings emit package v2, the version that carries a next CA, and the drive
# names its own CA pair, ca-current, which the CA leg moves (lib/engine.sh gen_sovereign).
rot_setup_ca() { export "NH_PACKAGE_$A=v2" "NH_PACKAGE_$B=v2" FE2E_CA_FILE=ca-current; }
rot_setup_ca-gap() { rot_setup_ca; }
rot_setup_ca-distrust() { rot_setup_ca; }

rot_rotate_args_ca() { echo "ca announce --next-ca $ROT_CA_DIR/ca-next.pem"; }
rot_rotate_args_ca-gap() { echo "ca gap --compromised --next-ca $ROT_CA_DIR/ca-gap.pem"; }
rot_rotate_args_ca-distrust() { echo "ca announce --next-ca $ROT_CA_DIR/ca-distrusted.pem"; }

# Before announce: the next CA, and its key where FED_CA_KEY names it.
rot_before_ca() { # $1 side, $2 partner
  rot_ca_mint "$1" ca-next
  rot_ca_key_to "$1" ca-next
}

# Before the gap: a new CA, its key where FED_CA_KEY names it, the core trusting it beside the
# CA it replaces, and the site's CA as goatbuilder reads it moved to it alone, so the profile
# derives it.
rot_before_ca-gap() { # $1 side, $2 partner
  local s="$1" old; old="$(rot_ca_now "$s")"
  echo "$old" > "$WORK/$s/keys/ca-gap-replaces"
  rot_ca_mint "$s" ca-gap
  rot_ca_key_to "$s" ca-gap
  rot_ca_core_roots "$s" ca-gap "$old"
  rot_ca_as_goatbuilder_reads "$s" ca-gap "rot-ca-gap-profile-next-$s"
}

# Before the announce of the CA the partner distrusts: that CA, and its key where FED_CA_KEY names it.
rot_before_ca-distrust() { # $1 side, $2 partner
  rot_ca_mint "$1" ca-distrusted
  rot_ca_key_to "$1" ca-distrusted
}

# The partner's state after it distrusts our CA $4 ($3 the step): its record names $4 in
# partner_retired, its file of our CAs (theirs-ca.pem) holds our current CA $5 alone with the
# old file kept beside it, and the file its edge trusts our edge by holds the same: in the lab
# the edge mounts <work>/pki/partner-ca.pem from the driver (goat_zenoh_edge_install_certs off).
rot_ca_distrusted_is() { # $1 the partner, $2 our side, $3 step, $4 the distrusted CA's fingerprint, $5 our current CA's name
  local them="$1" s="$2" step="$3" fp="$4" cur="$5" f="$RECORD/$3"
  rot_ca_record "$them" > "$f.json" 2>&1 || true
  docker cp -q "$(drv_host "$them"):/var/lib/goat-federation/$s/theirs-ca.pem" "$f-file.pem" 2>/dev/null || : > "$f-file.pem"
  docker cp -q "$(drv_host "$them"):/var/lib/goat-federation/$s/pki/partner-ca.pem" "$f-edge.pem" 2>/dev/null || : > "$f-edge.pem"
  rec "$step" -- bash -c "rot_ca_judge record '$f.json' '*' 'partner_retired=$fp'; a=\$?
    docker exec '$(drv_host "$them")' sh -c 'ls /var/lib/goat-federation/$s/theirs-ca.pem.distrusted-*' || { echo 'no kept copy of the old file'; a=1; }
    echo '## the file of our CAs'; rot_ca_judge set '$f-file.pem' $(rot_ca_fp "$WORK/$s/keys/$cur.pem") || a=1
    echo '## the edge'\''s file of our CAs'; rot_ca_judge set '$f-edge.pem' $(rot_ca_fp "$WORK/$s/keys/$cur.pem") || a=1
    exit \$a"
}

# After the announce of the CA the partner distrusts (rot_one's rotate).
rot_partner_step_ca-distrust() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" cur fp d pub fps o rc=0; cur="$(rot_ca_now "$s")"
  fp="$(rot_ca_fp "$WORK/$s/keys/ca-distrusted.pem")"
  rot_ca_record_is "$s" "rot-ca-distrust-announced-$s" announced "current=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")" "next=$fp"
  # Both sides move at once after the partner's step, as the gap does (rot_ca_both_from_11).
  ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes "$s" "$them" distrust "$cur" ca-distrusted
  rot_ca_stage "$s" "$them" "$(rot_rotate_args_ca-distrust "$s") --from 7" "rot-ca-on-distrust-$s"
  rot_ca_both_from_11 "$s" "$them" distrust
  # The partner distrusts it; our leaves stay on our current CA. Distrust runs phases 11 to 14
  # in one call, so it runs as phase 14 does (accept_as, with the acceptance surfaces): its own
  # phase 14 is strict acceptance from the partner's side.
  o="$RECORD/rot-ca-distrust-ran-$s.out"; rc=0
  OC_ACCEPT_CMD="rotate $s ca distrust --fingerprint $fp" rot_here "$o" accept_as "$them" "$s" "$AVENUE" || rc=$?
  rec "rot-ca-distrust-ran-$s" -- bash -c "tail -40 '$o'; exit $rc"
  [ "$rc" = 0 ] || rot_die "\`goatbuilder federate rotate $s ca distrust\` failed on $them (exit $rc): $o"
  rc=0
  rot_ca_distrusted_is "$them" "$s" "rot-ca-distrusted-$s" "$fp" "$cur"
  rot_ca_accept "$s" "$them" distrusted
  # The partner's phase 5 refuses our package while it names the distrusted CA (GB-319).
  d="$(docker exec "$(drv_host "$s")" sha256sum "/var/lib/goat-federation/$them/ours.canonical.json" | cut -d' ' -f1)"
  pub="$(cat "$WORK/$s/keys/signing.pub")"; fps="$(rot_ca_partner_fps "$s" "$cur" ca-distrusted)"
  o="$RECORD/rot-ca-distrust-refuses-package-$s.out"
  DRIVE_EXTRA="--accept-partner-package $d --partner-key $pub $fps" rot_here "$o" drive_x "$them" "$s" "$AVENUE" 5 5 || rc=$?
  rec "rot-ca-distrust-refuses-package-$s" -- bash -c "cat '$o'; [ $rc != 0 ] && grep -q 'GB-319' '$o'"
  # Our side recovers by the gap to another CA: announce refuses while our rotation is announced
  # (GB-318), and the gap replaces the next CA and retires our current one at once, so the data
  # stops until both sides move. The partner takes the package naming the new CA alone; our
  # side resumes from phase 7 and re-issues its leaves under it, as the ca-gap key does.
  rot_ca_mint_after_distrust "$s" "$cur"
  rot_ca_stage "$s" "$them" "ca gap --compromised --next-ca $ROT_CA_DIR/ca-after-distrust.pem" "rot-ca-distrust-recovery-gap-$s"
  rot_ca_record_is "$s" "rot-ca-distrust-recovery-recorded-$s" gap "next=$(rot_ca_fp "$WORK/$s/keys/ca-after-distrust.pem")" compromised "retired=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")"
  ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes "$s" "$them" after-distrust ca-after-distrust
  rot_ca_stage "$s" "$them" "ca gap --compromised --next-ca $ROT_CA_DIR/ca-after-distrust.pem --from 7" "rot-ca-distrust-recovery-resumed-$s"
  rot_ca_both_from_11 "$s" "$them" after-distrust
  rot_ca_leaves_under "$s" "rot-ca-distrust-recovery-leaves-$s" ca-after-distrust
  rot_ca_file_is "$s" "rot-ca-distrust-recovered-$s" ca-after-distrust
}
# The recovery's new CA, set up as rot_before_ca-gap sets up the ca-gap key's: its key where
# FED_CA_KEY names it, the core trusting it beside the CA it replaces ($2), and the site's CA as
# goatbuilder reads it moved to it, so the profile derives it (the gap waits for that: GB-318).
rot_ca_mint_after_distrust() { # $1 side, $2 our current CA
  local s="$1"
  rot_ca_mint "$s" ca-after-distrust
  rot_ca_key_to "$s" ca-after-distrust
  rot_ca_core_roots "$s" ca-after-distrust "$2"
  rot_ca_as_goatbuilder_reads "$s" ca-after-distrust "rot-ca-distrust-recovery-profile-$s"
}

# After announce (rot_one's rotate): the partner, our side, then switch and retire.
rot_partner_step_ca() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" cur next; cur="$(rot_ca_now "$s")"
  next="$(rot_ca_fp "$WORK/$s/keys/ca-next.pem")"
  rot_ca_record_is "$s" "rot-ca-announced-$s" announced "current=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")" "next=$next"
  rot_ca_partner_takes "$s" "$them" announce "$cur" ca-next
  rot_ca_ours_on "$s" "$them" announce "$(rot_rotate_args_ca "$s")"
  rot_ca_file_is "$s" "rot-ca-file-both-$s" "$cur" ca-next
  rot_ca_accept "$s" "$them" announce
  # switch: the core trusts the next CA before our leaves move to it.
  rot_ca_core_roots "$s" "$cur" ca-next
  rot_all_material "$s" "$RECORD/rot-ca-switch-$s-before.txt"
  rot_ca_stage "$s" "$them" "ca switch" "rot-ca-switch-$s-ran"
  rot_ca_record_is "$s" "rot-ca-switched-$s" switched "next=$next"
  rot_ca_ours_on "$s" "$them" switch
  rot_ca_leaves_under "$s" "rot-ca-leaves-next-$s" ca-next
  rot_ca_kept "$s" switch "$RECORD/rot-ca-switch-$s-before.txt"
  rot_ca_accept "$s" "$them" switch
  # FE2E_ROT_CA_STOP_AFTER=switch: a probe of the switch stage. The unit ends here, after
  # switch and its checks, and says why; the steps after it read BLOCKED. A measuring run
  # leaves it unset.
  if [ "${FE2E_ROT_CA_STOP_AFTER:-}" = switch ]; then rot_ca_stop_here "$s" switch; fi
  # retire: the site's CA as goatbuilder reads it moves to the next CA, then our package names it alone.
  rot_ca_as_goatbuilder_reads "$s" ca-next "rot-ca-profile-next-$s" "$cur"
  rot_all_material "$s" "$RECORD/rot-ca-retire-$s-before.txt"
  rot_ca_stage "$s" "$them" "ca retire" "rot-ca-retire-$s-ran"
  rot_ca_record_is "$s" "rot-ca-retired-$s" retired "current=$next" "next=" "retired=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")"
  rot_ca_partner_takes "$s" "$them" retire ca-next
  rot_ca_ours_on "$s" "$them" retire plain
  rot_ca_kept "$s" retire "$RECORD/rot-ca-retire-$s-before.txt"
  rot_ca_file_is "$s" "rot-ca-file-next-$s" ca-next
  if [ "${FE2E_ROT_CA_STOP_AFTER:-}" = retire ]; then rot_ca_stop_here "$s" retire; fi
}

# FE2E_ROT_CA_STOP_AFTER=<stage>: a probe of one stage. The unit ends after that stage on side
# $1 and its checks, and says why; the steps after it read BLOCKED. A measuring run leaves it unset.
rot_ca_stop_here() { # $1 side, $2 stage
  local l; for l in a2b b2a; do [ -e "$RECORD/flow-$l.pid" ] && touch "$RECORD/flow-$l.stop"; done
  printf '%s\n' "a probe of the $2 stage: the CA leg stops after $2 on $1 (FE2E_ROT_CA_STOP_AFTER=$2); the steps after it are not run" >> "$RECORD/stopped.reason"
  exit 0
}

# After the gap stopped at phase 5: the partner takes our package naming the new CA alone and
# both sides confirm the new agreement, then the same gap again, from phase 7, re-issues our
# leaves under it at phase 8.
rot_partner_step_ca-gap() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" old new; old="$(cat "$WORK/$s/keys/ca-gap-replaces")"
  new="$(rot_ca_fp "$WORK/$s/keys/ca-gap.pem")"
  rot_ca_record_is "$s" "rot-ca-gap-recorded-$s" gap "next=$new" compromised "retired=$(rot_ca_fp "$WORK/$s/keys/$old.pem")"
  ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes "$s" "$them" gap ca-gap
  rot_ca_stage "$s" "$them" "$(rot_rotate_args_ca-gap "$s") --from 7" "rot-ca-gap-resumed-$s-ran"
  rot_ca_both_from_11 "$s" "$them" gap
  rot_ca_leaves_under "$s" "rot-ca-gap-leaves-next-$s" ca-gap
  rot_ca_file_is "$s" "rot-ca-gap-file-next-$s" ca-gap
}

# Once both sides rotated: each side's CA file at the partner (its partner-ca.pem, which the
# partner's edge trusts) holds that side's CA alone; after the gap, each record is retired
# and stays marked compromised.
rot_ca_old_retired() { # $1 ca or ca-gap
  local k="$1" s them f want lines="" rc=0 out
  for s in "$NATED" "$PARTNER"; do them="$(other "$s")"
    f="$RECORD/rot-$k-partner-ca-$s.pem"
    docker cp -q "$(drv_host "$them"):/var/lib/goat-federation/$s/pki/partner-ca.pem" "$f" 2>/dev/null || : > "$f"
    if [ "$k" = ca ]; then want="$(rot_ca_fp "$WORK/$s/keys/ca-next.pem")"; else want="$(rot_ca_fp "$WORK/$s/keys/ca-gap.pem")"; fi
    out="$(rot_ca_judge set "$f" "$want" 2>&1)" || rc=1
    lines="$lines$s at $them: $out
"
    if [ "$k" = ca-gap ]; then
      rot_ca_record "$s" > "$RECORD/rot-$k-record-$s.json" 2>&1 || true
      out="$(rot_ca_judge record "$RECORD/rot-$k-record-$s.json" retired "current=$want" compromised 2>&1)" || rc=1
      lines="$lines$s record: $out
"
    fi
  done
  printf '%s' "$lines" > "$RECORD/rot-old-retired-$k.txt"
  rec "rot-old-retired-$k" -- bash -c "cat '$RECORD/rot-old-retired-$k.txt'; exit $rc"
}

# shellcheck shell=bash
# units/rotation-keys.d/ca.sh — our CA's rotation in the key-rotation scenario (ADR 1242,
# docs/design/federation-key-rotation.md §4 and §6), read by units/rotation.sh.
#
# Two keys. `ca` rotates each side's CA without a gap, in the stages goatbuilder runs:
#   announce  `rotate <partner> ca announce --next-ca <pem>`; the partner confirms our new
#             package, naming both CAs, and admits it; we confirm the agreement, admit and run
#             phases 11 to 13; strict acceptance on both sides.
#   switch    the site's core router trusts the next CA beside the current one first; then
#             `rotate <partner> ca switch`, admission and phases 11 to 13, where our leaves
#             move to the next CA; acceptance on both sides. The partner already trusts both.
#   retire    the site's CA as goatbuilder reads it moves to the next CA (setup, not a stage):
#             the CA certificate the drive names (FED_CA_CERT), the operator's profile
#             certificate re-issued under it and the context's roots, so the profile derives
#             it; then
#             `rotate <partner> ca retire`, the partner confirms our package naming the next
#             CA alone and admits it, and we confirm, admit and run phases 11 to 13.
# `ca-gap` is the gap rotation of a CA that may be compromised: the site's CA as goatbuilder
# reads it moves to a new CA first (the same setup), then `rotate <partner> ca gap --compromised --next-ca <pem>` runs to the partner's
# confirmation, the partner takes our package naming the new CA alone, and the same gap again
# re-issues our leaves; admission and phases 11 to 13 follow.
#
# The lab mints each new CA as the setup mints the first (lib/engine.sh gen_sovereign), with
# the operator's profile certificate re-issued under it, under $WORK/<side>/keys with its own
# name: the driver host mounts that folder read-only at /etc/fed-e2e, so it shows there with no
# copy. The setup's ca.pem and ca-key.pem are never written. The drive names its own CA pair,
# keys/ca-current.pem and keys/ca-current-key.pem (FE2E_CA_FILE, made by gen_sovereign from the
# setup's CA), as FED_CA_CERT and FED_CA_KEY; from the announce on the key of that pair is the
# next CA's (announce checks the key it reaches signs for the next CA, and the switch signs
# with it), and the certificate moves with the site's CA as goatbuilder reads it. `rotate <partner> ca distrust` is
# refused with GB-189 and is not driven (rotation.sh marks ca-distrust BLOCKED).

ROT_CA_DIR=/etc/fed-e2e

# The fingerprint goatbuilder gives a CA: sha256 over its DER.
rot_ca_fp() { # $1 a PEM certificate on this host
  printf 'sha256:%s\n' "$(openssl x509 -in "$1" -outform DER | sha256sum | cut -d' ' -f1)"
}
export -f rot_ca_fp

# The fingerprints of the certificates in a PEM file read on stdin, sorted, comma-joined.
rot_ca_fps() {
  python3 -c '
import hashlib, re, ssl, sys
t = sys.stdin.read()
pems = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", t, re.S)
print(",".join(sorted("sha256:" + hashlib.sha256(ssl.PEM_cert_to_DER_cert(p)).hexdigest() for p in pems)) or "none")'
}
export -f rot_ca_fps

# The partner's phase 5 flags: one --partner-ca-fingerprint per CA of side $1 named, read
# from the CA files the lab minted, as an operator reads their own CA aloud on the call. Phase 5
# compares them with the CA set our package names, so they never come from the package.
rot_ca_partner_fps() { # $1 side, $2... CA names
  local s="$1" n out=""; shift
  for n in "$@"; do out="$out --partner-ca-fingerprint $(rot_ca_fp "$WORK/$s/keys/$n.pem")"; done
  echo "${out# }"
}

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
print("compared:", sorted(x for x in a if x not in skip), "; problems:", problems or "none")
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
print(json.dumps({k: r.get(k) for k in ("stage", "current", "next", "compromised", "retired", "since")}))
bad = []
if r.get("stage") != rest[0]:
    bad.append(f"stage {r.get('stage')!r}, want {rest[0]!r}")
for c in rest[1:]:
    k, _, v = c.partition("=")
    if k == "compromised":
        if r.get("compromised") is not True: bad.append("not marked compromised")
    elif k == "retired":
        if v not in r.get("retired", []): bad.append(f"{v} not retired")
    elif (r.get(k) or "") != v:
        bad.append(f"{k} {r.get(k)!r}, want {v!r}")
print("problems:", bad or "none")
sys.exit(1 if bad else 0)
PY
}
export -f rot_ca_judge

# The CA side $1 issues under now (the setup's ca, then each new one the site's CA as goatbuilder reads it moves to).
rot_ca_now() { # $1 side
  cat "$WORK/$1/keys/ca-now" 2>/dev/null || echo ca
}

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

# The partner takes our new package after stage $3, as an operator does on the call: phase 5
# confirms the package the partner fetched by our copy's digest, with our verifying key and one
# fingerprint per CA we read aloud ($4..., the CA files the lab minted); phase 6 compares the
# agreement the partner composes with the digest of ours; then the partner's admission (the
# setup's review_and_admit, which installs the CA set phase 5 placed) and its phases 11 to 13.
rot_ca_partner_takes() { # $1 rotating side, $2 partner, $3 stage, $4... our CA names
  local s="$1" them="$2" t="$3" h w d pub fps ad o rc=0; shift 3
  h="$(drv_host "$s")"; w="/var/lib/goat-federation/$them"
  d="$(docker exec "$h" sha256sum "$w/ours.canonical.json" | cut -d' ' -f1)"
  pub="$(cat "$WORK/$s/keys/signing.pub")"
  fps="$(rot_ca_partner_fps "$s" "$@")"
  ad="$(docker exec "$h" sha256sum "$w/agreement.json" | cut -d' ' -f1)"
  o="$RECORD/rot-ca-partner-step-$t-$s.out"
  DRIVE_EXTRA="--accept-partner-package $d --partner-key $pub $fps --agreement-digest $ad" \
    rot_here "$o" drive_x "$them" "$s" "$AVENUE" 5 14 || rc=$?
  rec "rot-ca-partner-step-$t-$s" -- bash -c "cat '$o'; exit $rc"
  rec "rot-ca-partner-admit-$t-$s" -- bash -c "FAILS=0; review_and_admit '$them' '$s' '$N-rot'; [ \"\$FAILS\" = 0 ]"
  o="$RECORD/rot-ca-partner-from-11-$t-$s.out"; rc=0
  rot_here "$o" drive "$them" "$s" "$AVENUE" 11 13 || rc=$?
  rec "rot-ca-partner-from-11-$t-$s" -- bash -c "cat '$o'; exit $rc"
}

# Our side goes on after stage $3: with "confirm", phase 6 confirms the agreement the partner
# composed (its digest read from the partner's copy, as on the call); then admission and
# phases 11 to 13, as the leaves leg does.
rot_ca_ours_on() { # $1 side, $2 partner, $3 stage, [$4 confirm]
  local s="$1" them="$2" t="$3" ad o rc=0
  if [ "${4:-}" = confirm ]; then
    ad="$(docker exec "$(drv_host "$them")" sha256sum "/var/lib/goat-federation/$s/agreement.json" | cut -d' ' -f1)"
    o="$RECORD/rot-ca-confirm-$t-$s.out"
    DRIVE_EXTRA="--agreement-digest $ad" rot_here "$o" drive_x "$s" "$them" "$AVENUE" 6 6 || rc=$?
    rec "rot-ca-confirm-$t-$s" -- bash -c "cat '$o'; exit $rc"
  fi
  rec "rot-ca-admit-$t-$s" -- bash -c "FAILS=0; review_and_admit '$s' '$them' '$N-rot'; [ \"\$FAILS\" = 0 ]"
  o="$RECORD/rot-ca-from-11-$t-$s.out"; rc=0
  rot_here "$o" drive "$s" "$them" "$AVENUE" 11 13 || rc=$?
  rec "rot-ca-from-11-$t-$s" -- bash -c "cat '$o'; exit $rc"
}

# Both sides' peerings emit package v2, the version that carries a next CA, and the drive
# names its own CA pair, ca-current, which the CA leg moves (lib/engine.sh gen_sovereign).
rot_setup_ca() { export "NH_PACKAGE_$A=v2" "NH_PACKAGE_$B=v2" FE2E_CA_FILE=ca-current; }
rot_setup_ca-gap() { rot_setup_ca; }

rot_rotate_args_ca() { echo "ca announce --next-ca $ROT_CA_DIR/ca-next.pem"; }
rot_rotate_args_ca-gap() { echo "ca gap --compromised --next-ca $ROT_CA_DIR/ca-gap.pem"; }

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

# After announce (rot_one's rotate): the partner, our side, then switch and retire.
rot_partner_step_ca() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" cur next; cur="$(rot_ca_now "$s")"
  next="$(rot_ca_fp "$WORK/$s/keys/ca-next.pem")"
  rot_ca_record_is "$s" "rot-ca-announced-$s" announced "current=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")" "next=$next"
  rot_ca_partner_takes "$s" "$them" announce "$cur" ca-next
  rot_ca_ours_on "$s" "$them" announce confirm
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
  # retire: the site's CA as goatbuilder reads it moves to the next CA, then our package names it alone.
  rot_ca_as_goatbuilder_reads "$s" ca-next "rot-ca-profile-next-$s" "$cur"
  rot_all_material "$s" "$RECORD/rot-ca-retire-$s-before.txt"
  rot_ca_stage "$s" "$them" "ca retire" "rot-ca-retire-$s-ran"
  rot_ca_record_is "$s" "rot-ca-retired-$s" retired "current=$next" "next=" "retired=$(rot_ca_fp "$WORK/$s/keys/$cur.pem")"
  rot_ca_partner_takes "$s" "$them" retire ca-next
  rot_ca_ours_on "$s" "$them" retire confirm
  rot_ca_kept "$s" retire "$RECORD/rot-ca-retire-$s-before.txt"
  rot_ca_file_is "$s" "rot-ca-file-next-$s" ca-next
}

# After the gap stopped for the partner's confirmation: the partner takes our package naming
# the new CA alone, then the same gap again re-issues our leaves under it.
rot_partner_step_ca-gap() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" old new; old="$(cat "$WORK/$s/keys/ca-gap-replaces")"
  new="$(rot_ca_fp "$WORK/$s/keys/ca-gap.pem")"
  rot_ca_record_is "$s" "rot-ca-gap-recorded-$s" gap "next=$new" compromised "retired=$(rot_ca_fp "$WORK/$s/keys/$old.pem")"
  rot_ca_partner_takes "$s" "$them" gap ca-gap
  rot_ca_stage "$s" "$them" "$(rot_rotate_args_ca-gap "$s")" "rot-ca-gap-resumed-$s-ran"
  rot_ca_ours_on "$s" "$them" gap confirm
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

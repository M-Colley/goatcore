# shellcheck shell=bash
# units/rotation-keys.d/signing.sh — the signing key's rotation in the key-rotation scenario
# (ADR 1289, docs/design/federation-key-rotation.md §5 "rotate <partner> signing" and §6),
# read by units/rotation.sh.
#
# Ours: `rotate <partner> signing --new-seed <file>`, where <file> is an Ed25519 seed made by
# hand like the first (64 hex characters). goatbuilder copies the seed the peering resolves
# aside, writes the new seed over it, and runs from phase 3 to phase 5's stop with the
# previous seed set; the directory hand-over rebinds our entry to the new key, authorised by
# the old one.
#
# The setup's seed is in the keys folder the driver host mounts read-only at /etc/fed-e2e, so
# before a side rotates, the lab copies it to a writable file on the driver host, declares that
# file as the peering's edge group's goat_federation_signing_key (the value goatbuilder
# resolves first, for the rotate and for every run), and marks the side ($WORK/<side>/signing.rw)
# so the drive names the same file as FED_SIGNING_KEY (lib/engine.sh fe2e_signing_key). The new
# seed and its verifying key are minted on this host as the setup mints the first
# (lib/engine.sh gen_sovereign), as keys/signing-next.key and keys/signing-next.pub, so the
# driver host reads the seed at /etc/fed-e2e/signing-next.key. Lab test data.
#
# The partner's: the ordinary command from phase 5 with both values read on the call, our new
# verifying key (--partner-key) and our new package's digest (--accept-partner-package). The
# pair exchanges through the peering directory, so the partner's directory step fetches our new
# package itself (it verifies only under the new key) and its phase 5 re-binds our keyring line.
# Then its phases 11 to 13, and our own phases 5 to 13 with its values. partner-keyring
# passes when the partner's keyring line for us holds the new key; from then on
# keys/signing.pub is the new key, so every later step that reads our verifying key
# (rot_ca_partner_takes, the transport step) gives the one the partner holds.

# The edge group file that declares the side's writable seed, in the side's own repository.
rot_signing_group_var() { # $1 partner
  echo "ops/ansible/group_vars/${1}_edge/fed-e2e-signing-key.yml"
}

rot_rotate_args_signing() { echo "signing --new-seed /etc/fed-e2e/signing-next.key"; }

# A new seed for side $1 and its verifying key, as gen_sovereign makes the first.
rot_signing_mint() { # $1 side
  local d="$WORK/$1/keys"
  if ! { openssl genpkey -algorithm ed25519 -out "$d/signing-next.pem" 2>/dev/null \
    && openssl pkey -in "$d/signing-next.pem" -outform DER 2>/dev/null | tail -c 32 | od -An -tx1 | tr -d ' \n' > "$d/signing-next.key" \
    && openssl pkey -in "$d/signing-next.pem" -pubout -outform DER 2>/dev/null | tail -c 32 | base64 | tr -d '\n' > "$d/signing-next.pub"; }; then
    rot_die "signing.sh: could not mint $1's new signing seed"
  fi
  # 0644: the mount shows the seed to the driver's root as this host's file mode allows.
  chmod 0644 "$d/signing-next.pem" "$d/signing-next.key" "$d/signing-next.pub"
}

# Before the rotate: the writable seed, declared and named by the drive, and the new seed.
rot_before_signing() { # $1 side, $2 partner
  local s="$1" them="$2" h rw f
  h="$(drv_host "$s")"
  touch "$WORK/$s/signing.rw"
  rw="$(fe2e_signing_key "$s")"
  host_exec "$h" sh -c "install -d -m 0700 '$(dirname "$rw")' && { [ -e '$rw' ] || install -m 0600 /etc/fed-e2e/signing.key '$rw'; }" \
    || rot_die "signing.sh: could not make $s's seed writable at $h:$rw"
  f="$WORK/$s/signing-group-var.yml"
  printf 'goat_federation_signing_key: %s\n' "$rw" > "$f"
  core_declare "$s" "$(rot_signing_group_var "$them")" "$f" "$s: the peering with $them signs with the seed at $rw" \
    || rot_die "signing.sh: could not declare $s's seed for its peering with $them"
  rot_signing_mint "$s"
}

# After our rotate stopped at phase 5: the partner's step, then its keyring line for us.
rot_partner_step_signing() { # $1 side, $2 partner, $3 first|second
  local s="$1" them="$2" d pub fp ad po prc=0 fo frc=0 th
  th="$(drv_host "$them")"
  pub="$(cat "$WORK/$s/keys/signing-next.pub")"
  # Our new package's digest, read from our side as on the call; our CA fingerprints from the
  # CA files the lab minted; the agreement digest from the partner's side (the agreement
  # carries no verifying key, so it is the one held now).
  d="$(docker exec "$(drv_host "$s")" sha256sum "/var/lib/goat-federation/$them/ours.canonical.json" | cut -d' ' -f1)"
  fp="$(rot_ca_partner_fps "$s" "$(rot_ca_now "$s")")"
  ad="$(docker exec "$th" sha256sum "/var/lib/goat-federation/$s/agreement.json" | cut -d' ' -f1)"
  po="$RECORD/rot-partner-step-signing-$s.out"
  DRIVE_EXTRA="--accept-partner-package $d --partner-key $pub $fp --agreement-digest $ad" \
    rot_here "$po" drive_x "$them" "$s" "$AVENUE" 5 14 || prc=$?
  rec "rot-partner-step-signing-$s" -- bash -c "cat '$po'; exit $prc"
  fo="$RECORD/rot-partner-step-from-11-signing-$s.out"
  rot_here "$fo" drive "$them" "$s" "$AVENUE" 11 13 || frc=$?
  rec "rot-partner-step-from-11-signing-$s" -- bash -c "cat '$fo'; exit $frc"
  local f0="$FAILS"
  rec "rot-partner-keyring-$s" -- bash -c \
    "l=\$(docker exec '$th' grep -E '^$s=' /var/lib/goat-federation/$s/keys.txt); echo \"$them's keyring: \$l\"; echo 'want:   $s=$pub'; [ \"\$l\" = '$s=$pub' ]"
  if [ "$FAILS" = "$f0" ]; then
    cp "$WORK/$s/keys/signing-next.pub" "$WORK/$s/keys/signing.pub"
  fi
  # Our side carries on, as ca.sh's rot_ca_ours_on does: our rotate stopped at phase 5's stop.
  # Our phase 5 runs again with the values read aloud on the call, the partner's verifying key
  # and CA fingerprint (both unchanged): that confirmation is what rewrites our keyring, our
  # own line with our new key included (crates/goatbuilder/src/federate/confirm.rs,
  # write_keyring), so compose binds the key our new package is signed with. A plain run from
  # 5 stops there again, and one from 6 keeps our old key in our keyring.
  local oo="$RECORD/rot-ours-on-signing-$s.out" orc=0 tpub tfp
  tpub="$(cat "$WORK/$them/keys/signing.pub")"
  tfp="$(rot_ca_partner_fps "$them" "$(rot_ca_now "$them")")"
  DRIVE_EXTRA="--partner-key $tpub $tfp" rot_here "$oo" drive_x "$s" "$them" "$AVENUE" 5 13 || orc=$?
  rec "rot-ours-on-signing-$s" -- bash -c "cat '$oo'; exit $orc"
}

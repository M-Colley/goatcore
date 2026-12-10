# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Inventory rows S3 and P46. Class 5: two portal command-line tools write for
# the whole goatnet and run at the hub only, and each refuses at any other site
# (gate row I6). The hub is A, as the installer records it at both sites
# (../run.sh). Before the cut A holds an assigned slot whose onboarding tarball
# is on each site's disk. While cut off, both tools run at A and at B.
#
# Driven by: the real binaries, built from this tree (admin-stores.sh), against
# each site's registry: pubsub-export (ops/goat-zenoh-portal/cmd/pubsub-export),
# which writes the state repository, and goat-zenoh-portal rr3p-reissue --apply
# (cmd/portal), which records the tarball's leaf in slot_leaves. Each reads
# whether it is at the hub from the registry, portal_at_hub().
#
# Pass beyond the common conditions: at B each tool refuses with its catalog
# code (GB-568, GB-569), writes no state repository, and leaves every table of
# B's registry as it was; at A the export writes its manifest and the reissue
# records the leaf.

ANCHOR="$(openssl rand -hex 16)"
EXPECT=""

seed() {
  reg_sites
  reg a "INSERT INTO slots (slot_id, idx) VALUES ('$ANCHOR', 0);" >/dev/null
  reg_ranges a:0-0
  reg_claim_idx a "harness-rr3p-$(xid | cut -c1-8)" >/dev/null
  # The slot's onboarding tarball, as the portal mints it: its leaf's CN is the
  # anchor. Each site's own disk holds it; this one directory stands for both.
  mkdir -p "$SCRATCH/c5t/bundles"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 100 -subj "/CN=$ANCHOR" \
    -keyout "$SCRATCH/c5t/key.pem" -out "$SCRATCH/c5t/$ANCHOR-cert.pem" 2>/dev/null
  tar -czf "$SCRATCH/c5t/bundles/goat-onboarding-$ANCHOR-1.tar.gz" -C "$SCRATCH/c5t" "$ANCHOR-cert.pem"
  rm -f "$SCRATCH/c5t/key.pem"
}

c5t_digest() { # c5t_digest <site>  -> one md5 over every row of every public table of that site's registry
  reg "$1" "SELECT md5(string_agg(d, '' ORDER BY t)) FROM (
              SELECT c.relname AS t, (xpath('/row/d/text()', query_to_xml(format(
                'SELECT md5(coalesce(string_agg(r::text, E''\\n'' ORDER BY r::text), '''')) AS d FROM public.%I r', c.relname),
                false, true, '')))[1]::text AS d
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')) x;"
}
# reg_tool replaces the literal $DSN in an argument with the site's DSN.
# shellcheck disable=SC2016
c5t_run() { # c5t_run <site>   both tools at that site; their output in $SCRATCH/<site>.export and <site>.reissue
  local s="$1"
  reg_tool "$s" "$SCRATCH/c5t" pubsub-export --dsn '$DSN' --schema-dir /work/schemas-"$s" --out-dir /work/out-"$s" \
    > "$SCRATCH/$s.export" || true
  reg_tool "$s" "$SCRATCH/c5t" goat-zenoh-portal rr3p-reissue --apply --identity-model per-uuid-slot-pool \
    --db-dsn '$DSN' --vendor-bundle-dir /work/bundles --acl-config= > "$SCRATCH/$s.reissue" || true
}
write_a() { c5t_run a; }
write_b() {
  c5t_digest b > "$SCRATCH/b.before"
  c5t_run b
  c5t_digest b > "$SCRATCH/b.after"
}

c5t_has() { # c5t_has <file> <text>  -> "yes" when the file holds the text, else what it holds
  if grep -qF "$2" "$1"; then echo yes; else cat "$1"; fi
}
check() {
  expect_eq "b: pubsub-export refuses" "$(c5t_has "$SCRATCH/b.export" "pubsub-export refuses (GB-568)")" yes
  expect_eq "b: rr3p-reissue refuses" "$(c5t_has "$SCRATCH/b.reissue" "rr3p-reissue refuses (GB-569)")" yes
  expect_eq "b: no state repository or schema store written" \
    "$([[ -e "$SCRATCH/c5t/out-b" || -e "$SCRATCH/c5t/schemas-b" ]] && echo written || echo none)" none
  expect_eq "b: B's registry digest read" "$(grep -cE '^[0-9a-f]{32}$' "$SCRATCH/b.before")" 1
  expect_eq "b: B's registry unchanged by the refused tools" "$(cat "$SCRATCH/b.after")" "$(cat "$SCRATCH/b.before")"
  expect_eq "a: pubsub-export writes the manifest" "$([[ -f "$SCRATCH/c5t/out-a/MANIFEST.yaml" ]] && echo yes)" yes
  expect_eq "a: rr3p-reissue records the leaf" "$(c5t_has "$SCRATCH/a.reissue" "recorded 1 bundle leaf")" yes
  # slot_leaves is not in the harness's portal repset (registry.go
  # ReplicatedTables), so the leaf is checked at the hub only.
  expect_eq "a: the tarball's leaf in slot_leaves" \
    "$(reg a "SELECT count(*) FROM slot_leaves WHERE slot_id = '$ANCHOR';")" 1
}

# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P47, P48. Class 2: a carriage pod's record and its generation number
# belong to the site that owns the pod's slot (design §5.3). Slot idx 0 is in
# A's range and A claimed it; A registered the pod and numbered generation 1.
# While cut off, A's rendering changes and A numbers generation 2; B is asked
# to re-register the pod with another local authority, to serve the pod a
# rendering with the stored hash, and to number a rendering with another hash.
#
# Driven by: POST /api/carriage/pods through the portal's own route (reg_api);
# the generation through SQL, as IssueCarriageGeneration writes it (the route
# needs the pod's own key and a signer the harness does not hold).
#
# Pass beyond the common conditions: B's re-registration is refused (409
# not_owner_site, naming site_a); B serves the stored number for the stored
# hash and numbers nothing for another; after heal the pod holds A's
# generation 2 and A's hash at both sites, and its owner (its slot's) is
# site_a.

V="h$(xid | cut -c1-9)"
H="c2g-$RUN"
EXPECT=""

pod() { reg "$1" "SELECT slot_id FROM slots WHERE idx = 0 AND assigned_to = '$H';"; }
register() { # register <site> <cert cn>  -> "<http status> <error code>"
  reg_api "$1" POST /api/carriage/pods \
    "{\"pod_slot\": \"$(pod "$1")\", \"org\": \"$V\", \"local_authority\": [{\"identity\": \"x509:operator\", \"cert_cn\": \"$2\"}]}"
}
generation() { # generation <site> <content hash>  -> the number served, or "refused: <message>"
  # IssueCarriageGeneration: the stored number for the stored hash; otherwise
  # the next number, issued now.
  local p stored out
  p="$(pod "$1")"
  stored="$(reg "$1" "SELECT content_hash || ' ' || generation FROM carriage_pods WHERE pod_slot = '$p';")"
  if [[ "${stored% *}" == "$2" && "${stored#* }" -gt 0 ]]; then echo "${stored#* }"; return 0; fi
  if out="$(reg "$1" "UPDATE carriage_pods SET generation = generation + 1, content_hash = '$2',
                        issued_at = greatest($(now_s), coalesce(issued_at, 0) + 1), updated_at = $(now_s)
                      WHERE pod_slot = '$p' RETURNING generation;" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(grep -E 'ERROR' <<<"$out" | sed -E 's/^.*ERROR: *//' | paste -sd ' ' -)"
  fi
}

seed() {
  local i sql=""
  reg_sites; reg_org a "$V"
  for i in 0 1 2 3; do sql+="INSERT INTO slots (slot_id, idx) VALUES ('$(xid)$(xid | cut -c1-12)', $i);"; done
  reg a "$sql" >/dev/null
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx a "$H" > "$SCRATCH/claim"
  sync_all
  register a pod-a.example.org > "$SCRATCH/register-a"
  generation a hash-1 > "$SCRATCH/gen-a-1"
}
write_a() { generation a hash-a > "$SCRATCH/a"; }
write_b() {
  register b pod-b.example.org > "$SCRATCH/b-register"
  cp "$SCRATCH/reg_api.message" "$SCRATCH/b-register.message"
  generation b hash-1 > "$SCRATCH/b-same"
  generation b hash-b > "$SCRATCH/b-other"
}

check() {
  local s p
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: A registers the pod" "$(cat "$SCRATCH/register-a")" "201 -"
  expect_eq "a: A numbers the first generation" "$(cat "$SCRATCH/gen-a-1")" 1
  expect_eq "a: A numbers its new rendering" "$(cat "$SCRATCH/a")" 2
  expect_eq "b: B re-registers A's pod" "$(cat "$SCRATCH/b-register")" "409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/b-register.message")" 1
  expect_eq "b: B serves the stored number for the stored hash" "$(cat "$SCRATCH/b-same")" 1
  expect_eq "b: B numbers another rendering" "$(sed 's/^refused:.*site site_a.*/refused by site_a/' "$SCRATCH/b-other")" "refused by site_a"
  for s in a b; do
    p="$(pod "$s")"
    expect_eq "$s: the pod's generation and hash" \
      "$(reg "$s" "SELECT generation || ' ' || content_hash FROM carriage_pods WHERE pod_slot = '$p';")" "2 hash-a"
    expect_eq "$s: the pod's local authority" \
      "$(reg "$s" "SELECT local_authority::jsonb->0->>'cert_cn' FROM carriage_pods WHERE pod_slot = '$p';")" pod-a.example.org
    expect_eq "$s: the pod's owner" "$(reg "$s" "SELECT portal_carriage_pod_owner('$p');")" site_a
  done
}

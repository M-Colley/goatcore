# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# The hub sends one invitation and retains its bindings locally. The spoke
# tries to queue an invitation, which its store refuses as off-owner, and
# records the departure. After heal the hub can prepare workstation cleanup
# and both sites still hold the departure.
EXPECT=""

github_lifecycle() {
  local site="$1" phase="$2"
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" \
    -v "$WORK/github-lifecycle.test:/usr/local/bin/github-lifecycle.test:ro" \
    -e TEST_GITHUB_PARTITION_PHASE="$phase" -e TEST_GITHUB_PARTITION_SITE="site_$site" \
    -e TEST_GITHUB_PARTITION_DSN="host=$PFX-$site user=postgres password=$PW dbname=id_console_onboard sslmode=disable" \
    -e TEST_GITHUB_PARTITION_ID="$(cat "$SCRATCH/invite-id")" \
    --entrypoint /usr/local/bin/github-lifecycle.test "$IMAGE" -test.run '^TestGitHubLifecyclePartition$'
}

seed() {
  local console="$REPO/ops/goat-id-console" go_image
  go_image="$(awk '$1 == "FROM" && $3 == "AS" && $4 == "build" { print $2; exit }' "$console/Dockerfile")"
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e CGO_ENABLED=0 -e GOWORK=off \
    -v "$console:/src:ro" -v "$WORK:/out" -w /src "$go_image" \
    go test -c -o /out/github-lifecycle.test ./internal/handlers
  con_admit a "c6-invite-$RUN" "c6-invite-$RUN@example.org" > "$SCRATCH/invite-id"
  runner_cycle a
}

write_a() { github_lifecycle a grant; }

write_b() {
  github_lifecycle b check
  op b POST "/onboarding/$(cat "$SCRATCH/invite-id")/offboard-cut" -o /dev/null -w '%{http_code} %{redirect_url}' \
    --data-urlencode "csrf=$(op_csrf b)" --data-urlencode "reason_class=left-service" \
    --data-urlencode "effective=$(date -u +%F)" > "$SCRATCH/departure"
}

after_heal() {
  github_lifecycle b check
  github_lifecycle a prepare
}

check() {
  local site invitation
  invitation="$(cat "$SCRATCH/invite-id")"
  expect_eq "spoke queued the departure" "$(sed -n 's/.*[?&]flash=\([^&]*\).*/\1/p' "$SCRATCH/departure")" offboard_cut_queued
  for site in a b; do
    expect_eq "$site: departure retained" "$(cdb "$site" "SELECT status FROM onboard_proposals WHERE id='$invitation';")" offboard-requested
  done
  expect_eq "hub: exactly one invitation and a closed queue" "$(cdb a "
    SELECT jsonb_array_length(history::jsonb) || ':' || (history::jsonb->0->>'state') || ':' || closed::text || ':' || pending
    FROM onboard_security_advance WHERE proposal_id='$invitation';")" "1:invited:true:"
  expect_eq "spoke: no private invitation state" "$(cdb b "SELECT count(*) FROM onboard_security_advance WHERE proposal_id='$invitation';")" 0
}

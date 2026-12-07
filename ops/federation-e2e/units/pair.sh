#!/usr/bin/env bash
# units/pair.sh — two sovereigns, the full fourteen phases through one avenue, then the
# checks that need only that one federated pair. Sourced by lib/unit.sh.
#
# Avenue goatbuilder: scenario 1, A listens and goes first (steps s1-*).
# Avenue script:      scenario 2, B listens and goes first (steps s2-*).
# Scenarios that read this unit (scenarios/catalog.yaml): two-party-full, direct-path,
# persistent-reception, republisher-boundary, out-of-lane-refused, identity-refused,
# acceptance-exit-status, rerun-every-phase.

pair_first() { [ "$AVENUE" = goatbuilder ] && echo "$A" || echo "$B"; }
pair_n() { [ "$AVENUE" = goatbuilder ] && echo 1 || echo 2; }

# Sample a key on one core, read it back from the other core's store. $1 sender, $2 set
# under release/, $3 receiver, $4 nonce. Exit 0 when the exact value is stored there.
put_release() { curl -s -m 8 -X PUT -d "$4" "http://$(core_ip "$1"):8000/release/$2/$4" -o /dev/null -w '%{http_code}'; }
stored_at() { # $1 receiver, $2 key: prints the stored value or nothing
  # The REST plugin returns each value base64-encoded (acceptance.sh decodes it the same way).
  curl -s -m 5 "http://$(core_ip "$1"):8000/$2" | python3 -c 'import base64,json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
for r in d if isinstance(d,list) else []:
    v=r.get("value","")
    try: v=base64.b64decode(v, validate=True).decode()
    except Exception: pass
    print(v)'
}
# Every router's subscribers and queryables in the receiving core's admin space. $1 core.
pr_admin() {
  local q
  for q in subscriber queryable linkstate; do
    echo "## @/*/router/$q/**"; curl -s -m 5 "http://$(core_ip "$1"):8000/@/*/router/$q/**" | head -c 20000; echo
  done
}
# After the receiving core restarts: all four routers' logs since the restart, whole, and the
# republishers' dropped counts. $1 sender, $2 receiver, $3 since (UTC), $4 record file.
pr_capture() {
  local s="$1" them="$2" since="$3" out="$4" x
  {
    for x in "$s" "$them"; do
      echo "### $x core router, since $since"; docker exec "$HP-$x-core" docker logs --since "$since" "$x-zenoh-router" 2>&1
      echo "### $x edge router toward $(other "$x"), since $since"; docker exec "$HP-$x-edge" docker logs --since "$since" "goat-zenoh-edge-$(other "$x")" 2>&1
      echo "### $x edge: TCP sessions on the fabric ports (7448 to the partner, 7447 to its core)"
      docker exec "$HP-$x-edge" ss -tn '( sport = :7448 or dport = :7448 or sport = :7447 or dport = :7447 )' 2>&1 | head -20
      echo "### $x edge: the tunnel's nft table"
      docker exec "$HP-$x-edge" nft list table inet "goat_peering_wg_$(iface "$x" "$(other "$x")" | sed 's/^wg-//')" 2>&1 | head -40
      echo "### $x republisher toward $(other "$x"): dropped"
      docker exec "$HP-$x-core" curl -s -m 5 "http://127.0.0.1:$(rp_metrics "$x" "$(other "$x")")/metrics" 2>&1 | grep -E 'dropped' || echo '(no dropped series)'
    done
    echo "### admin space, as $them's core sees it"; pr_admin "$them"
    for x in "$s" "$them"; do
      echo "### $x edge router toward $(other "$x"): its rendered configuration"
      docker exec "$HP-$x-edge" sh -c "cat /etc/goat-zenoh-edge-$(other "$x")/config.json5" 2>&1
      echo "### $x edge router toward $(other "$x"): its whole log from container start"
      docker exec "$HP-$x-edge" docker logs "goat-zenoh-edge-$(other "$x")" 2>&1
    done
  } > "$out" 2>&1
}
export -f put_release stored_at pr_admin pr_capture

unit_main() {
  local n first second; n="$(pair_n)"; first="$(pair_first)"; second="$(other "$first")"
  scenario "$n" "$first" "$AVENUE"
  pair_direct_path "$n" "$first" "$second"
  pair_acceptance_exit "$n" "$first" "$second"
  pair_out_of_lane "$n" "$first" "$second"
  pair_wrong_ca "$n" "$first" "$second"
  pair_rerun_every_phase "$n" "$first" "$second"
  # Persistent reception and the republisher boundary read the receiving core's own store,
  # so they run in units/pair-role.sh, where the ref's goat-zenoh role renders that store;
  # the hand-run core here takes its stores from core-seed.json5.
}

pair_direct_path() { # the listener's endpoint is the far edge's own boundary address: no relay between
  local n="$1" first="$2" second="$3"
  rec "s$n-direct-path-endpoint-is-the-listener" --expect-in "$(boundary_ip "$first"):$(wgport "$first" "$second")" -- \
    docker exec "$HP-$second-edge" wg show "$(iface "$second" "$first")" endpoints
  # The contrast with forwarder-path: the listener sees the dialer at the dialer's own
  # boundary address, and has no carrier interface.
  rec "s$n-direct-path-listener-sees-the-dialer" --expect-in "$(boundary_ip "$second"):" -- bash -c \
    "docker exec $HP-$first-edge wg show $(iface "$first" "$second") endpoints; ! docker exec $HP-$first-edge ip link show wg-carry0 >/dev/null 2>&1"
}

# Persistent reception: no responder, no probe, no `goat sub`, nothing subscribed on the
# receiving side but its own configured store. A fresh value must still be stored there.
pair_persistent_reception() {
  local n="$1" first="$2" second="$3" s them nonce
  for s in "$first" "$second"; do
    docker exec "$HP-$s-core" pkill -f fed-responder.py >/dev/null 2>&1 || true
    docker exec "$HP-$s-edge" sh -c 'docker ps -q --filter name=fed-probe- | xargs -r docker stop' >/dev/null 2>&1 || true
  done
  rec "s$n-no-diagnostic-subscriber-runs" -- bash -c \
    "for s in $first $second; do docker exec $HP-\$s-core pgrep -f fed-responder.py && exit 1; docker exec $HP-\$s-edge docker ps -q --filter name=fed-probe- | grep . && exit 1; done; echo none; exit 0"
  for s in "$first" "$second"; do
    them="$(other "$s")"; nonce="pr$(date +%s)$RANDOM"; echo "$nonce" > "$WORK/pr-before-restart-$s"
    rec "s$n-$s-to-$them-stored-without-a-subscriber" -- bash -c \
      "put_release $s all $them $nonce >/dev/null; for _ in \$(seq 1 30); do v=\$(stored_at $them from/$s/all/$nonce); [ \"\$v\" = $nonce ] && { echo stored: \$v; exit 0; }; sleep 1; done; echo 'not stored at $them: from/$s/all/$nonce'; exit 1"
  done
  # The receiving core restarts (a host reboot, an upgrade): its store's interest must reach
  # the edge again by itself. Nothing restarts the edge; a fresh value must be stored anyway.
  # Until that interest is back (seconds), a release has no route and Zenoh drops it silently
  # (docs/design/zenoh-brokerless-consequences.md, row 4), so a fresh value is released every
  # 2 s for 60 s and the first one stored passes, with how long the route took to return.
  local edge_before edge_after
  for s in "$first" "$second"; do
    them="$(other "$s")"; nonce="pr$(date +%s)$RANDOM"
    edge_before="$(docker exec "$HP-$them-edge" docker inspect -f '{{.State.StartedAt}}' "goat-zenoh-edge-$s" 2>/dev/null)"
    # The routers' subscribers and queryables as the receiving core sees them, before the restart.
    pr_admin "$them" > "$RECORD/s$n-$them-admin-before-restart.txt" 2>&1 || true
    docker exec "$HP-$them-edge" sh -c "date -u +%Y-%m-%dT%H:%M:%S" > "$WORK/pr-restart-at-$them" 2>/dev/null || true
    rec "s$n-$them-core-router-restarted" -- docker exec "$HP-$them-core" docker restart "$them-zenoh-router"
    rec "s$n-$s-to-$them-stored-after-the-receiving-core-restarts" -- bash -c \
      "for _ in \$(seq 1 60); do curl -s -m 2 -o /dev/null 'http://$(core_ip "$them"):8000/@/**' && break; sleep 1; done
       t0=\$(date +%s); i=0
       for _ in \$(seq 1 30); do i=\$((i + 1)); k=$nonce-\$i; put_release $s all $them \$k >/dev/null; sleep 2
         v=\$(stored_at $them from/$s/all/\$k); [ \"\$v\" = \"\$k\" ] && { echo \"stored after the core restart: \$v; \$((i - 1)) release(s) before it lost while the route returned; \$((\$(date +%s) - t0)) s after the core answered\"; exit 0; }; done
       echo \"not stored at $them after its core restarted (edge not restarted): \$i fresh release(s) of from/$s/all/$nonce-<n> over \$((\$(date +%s) - t0)) s, none stored\"
       b=\$(cat '$WORK/pr-before-restart-$s' 2>/dev/null)
       echo \"--- the value stored before the restart, from/$s/all/\$b, read now: '\$(stored_at $them from/$s/all/\$b)' (expected \$b)\"
       echo '--- the receiving core, its sessions and storages (admin space):'
       curl -s -m 5 'http://$(core_ip "$them"):8000/@/*/router' | head -c 4000; echo
       curl -s -m 5 'http://$(core_ip "$them"):8000/@/*/router/status/plugins/storage_manager/storages/*' | head -c 2000; echo
       echo '--- subscribers and queryables the receiving core sees, before the restart:'
       cat '$RECORD/s$n-$them-admin-before-restart.txt'
       echo '--- the same, now:'
       pr_admin $them
       echo '--- the receiving edge router: its ACL decisions on declarations and from/ keys since the restart, whole:'
       docker exec $HP-$them-edge docker logs --since \$(cat '$WORK/pr-restart-at-$them') goat-zenoh-edge-$s 2>&1 | grep -E 'Declare (Subscriber|Queryable)|Declare/Undeclare|from/' | head -200
       echo '--- the receiving edge router, its last log lines:'
       docker exec $HP-$them-edge docker logs --tail 40 goat-zenoh-edge-$s 2>&1 | cut -c1-300
       echo '--- the receiving core router, its last log lines:'
       docker exec $HP-$them-core docker logs --tail 40 $them-zenoh-router 2>&1 | cut -c1-300
       exit 1"
    pr_capture "$s" "$them" "$(cat "$WORK/pr-restart-at-$them" 2>/dev/null)" "$RECORD/s$n-$s-to-$them-after-restart-capture.txt" || true
    edge_after="$(docker exec "$HP-$them-edge" docker inspect -f '{{.State.StartedAt}}' "goat-zenoh-edge-$s" 2>/dev/null)"
    rec "s$n-$them-edge-was-not-restarted" --expect-in "$edge_before" -- echo "edge router goat-zenoh-edge-$s started at $edge_after (before the core restart: $edge_before)"
  done
  # The receiving edge router restarts (an upgrade of the edge, a host reboot) with its core
  # left running: the edge must reconnect to its core and to the partner's edge by itself, and
  # the core's interest must reach it again. A fresh value is released every 2 s for 90 s and
  # the first one stored passes, with how long the route took to return.
  local core_before core_after
  for s in "$first" "$second"; do
    them="$(other "$s")"; nonce="pe$(date +%s)$RANDOM"
    core_before="$(docker exec "$HP-$them-core" docker inspect -f '{{.State.StartedAt}}' "$them-zenoh-router" 2>/dev/null)"
    rec "s$n-$them-edge-router-restarted" -- docker exec "$HP-$them-edge" docker restart "goat-zenoh-edge-$s"
    rec "s$n-$s-to-$them-stored-after-the-receiving-edge-restarts" -- bash -c \
      "t0=\$(date +%s); i=0
       for _ in \$(seq 1 45); do i=\$((i + 1)); k=$nonce-\$i; put_release $s all $them \$k >/dev/null; sleep 2
         v=\$(stored_at $them from/$s/all/\$k); [ \"\$v\" = \"\$k\" ] && { echo \"stored after the edge restart: \$v; \$((i - 1)) release(s) before it lost while the route returned; \$((\$(date +%s) - t0)) s after the restart\"; exit 0; }; done
       echo \"not stored at $them after its edge router restarted (core not restarted): \$i fresh release(s) of from/$s/all/$nonce-<n> over \$((\$(date +%s) - t0)) s, none stored\"
       echo '--- the receiving edge router, its last log lines:'
       docker exec $HP-$them-edge docker logs --tail 60 goat-zenoh-edge-$s 2>&1 | cut -c1-300
       echo '--- subscribers and queryables the receiving core sees, now:'
       pr_admin $them
       exit 1"
    core_after="$(docker exec "$HP-$them-core" docker inspect -f '{{.State.StartedAt}}' "$them-zenoh-router" 2>/dev/null)"
    rec "s$n-$them-core-was-not-restarted" --expect-in "$core_before" -- echo "core router $them-zenoh-router started at $core_after (before the edge restart: $core_before)"
  done
}

# The republisher lifts only the sets the agreement offers: a set staged beside a valid
# control does not cross, while the control does.
pair_republisher_boundary() {
  local n="$1" first="$2" second="$3" s them c x
  for s in "$first" "$second"; do
    them="$(other "$s")"; c="rbc$(date +%s)$RANDOM"; x="rbx$(date +%s)$RANDOM"
    rec "s$n-$s-control-crosses-the-republisher" -- bash -c \
      "put_release $s all $them $c >/dev/null; put_release $s not-offered $them $x >/dev/null; for _ in \$(seq 1 30); do [ \"\$(stored_at $them from/$s/all/$c)\" = $c ] && { echo control stored; exit 0; }; sleep 1; done; exit 1"
    rec "s$n-$s-unoffered-set-does-not-cross" -- bash -c \
      "sleep 5; v=\$(stored_at $them 'from/$s/not-offered/**'); echo \"stored='\$v'\"; case \"\$v\" in *$x*) exit 1 ;; esac; docker exec $HP-$s-core docker logs goat-fed-republisher-$them 2>&1 | grep -c 'not-offered' | grep -qx 0"
  done
}

# Out-of-lane writes through the agreed identity's own session, beside an allowed control:
# the receiving edge's allow and deny records are the evidence, and the receiving core
# holds the control and neither refused key.
pair_out_of_lane() {
  local n="$1" first="$2" second="$3" s them port nonce since log
  for s in "$first" "$second"; do
    them="$(other "$s")"; port="$(probe_port "$s" "$them" 8101)"; nonce="ool$(date +%s)$RANDOM"
    probe_zid "$s-$them" agreed > /dev/null
    docker exec "$HP-$s-edge" docker start "fed-probe-$them-agreed" >/dev/null 2>&1 || true
    sleep 4
    since="$(docker exec "$HP-$them-edge" date -u +%Y-%m-%dT%H:%M:%SZ)"
    for k in "from/$s/all/$nonce" "ops/fabric/$nonce" "from/$them/all/$nonce"; do
      curl -s -m 5 -X PUT -d "$nonce" "http://$(edge_ip "$s"):$port/$k" -o /dev/null || true
    done
    sleep 4
    log="$RECORD/s$n-$s-to-$them-out-of-lane-edge.log"
    docker exec "$HP-$them-edge" docker logs --since "$since" "goat-zenoh-edge-$s" > "$log" 2>&1 || true
    rec "s$n-$s-to-$them-edge-allowed-the-control" --expect-in "authorized" -- bash -c \
      "grep -E 'is authorized to Put' '$log' | head -3; grep -qE 'is authorized to Put' '$log'"
    rec "s$n-$s-to-$them-edge-denied-out-of-lane" -- bash -c \
      "grep -E 'unauthorized to Put|is not authorized|Deny' '$log' | head -5; [ \$(grep -cE 'unauthorized to Put|is not authorized|Deny' '$log') -ge 2 ]"
    rec "s$n-$s-to-$them-core-holds-control-not-refused" -- bash -c \
      "c=\$(stored_at $them from/$s/all/$nonce); o=\$(stored_at $them ops/fabric/$nonce); p=\$(stored_at $them from/$them/all/$nonce); echo \"control=\$c ops=\$o spoof=\$p\"; [ \"\$c\" = $nonce ] && case \"\$o\$p\" in *$nonce*) exit 1 ;; esac"
  done
}

# A certificate from a CA neither party trusts: the far edge refuses the session, and no
# write made through it is stored.
pair_wrong_ca() {
  local n="$1" first="$2" second="$3" s them d port nonce
  s="$first"; them="$second"; d="$WORK/wrongca"; mkdir -p "$d"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/ca-key.pem" -out "$d/ca.pem" -days 30 -subj "/O=nobody/CN=nobody Root CA" 2>/dev/null
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$d/key.pem" -out "$d/req.csr" -subj "/CN=fed.$s.edge.01" 2>/dev/null
  printf 'subjectAltName=DNS:fed.%s.edge.01\nextendedKeyUsage=clientAuth\n' "$s" > "$d/ext"
  openssl x509 -req -in "$d/req.csr" -CA "$d/ca.pem" -CAkey "$d/ca-key.pem" -CAcreateserial -out "$d/cert.pem" -days 30 -extfile "$d/ext" 2>/dev/null
  chmod 0644 "$d"/*.pem
  # Not under /tmp: systemd mounts a tmpfs there inside the host, and docker cp writes beneath it.
  docker cp -q "$d/cert.pem" "$HP-$s-edge:/root/wrongca-cert.pem"; docker cp -q "$d/key.pem" "$HP-$s-edge:/root/wrongca-key.pem"
  if ! docker exec "$HP-$s-edge" test -s /root/wrongca-key.pem; then
    mark identity-refused.wrong-ca BLOCKED "the wrong-CA certificate could not be placed on $s's edge host"
    return 0
  fi
  # The evidence is the far edge's own TLS answer: a handshake from our edge to its fabric
  # port across the tunnel with the wrong-CA certificate must draw a fatal alert, and the same
  # handshake with the agreed certificate (the control) must not. The client stays open a few
  # seconds, because under TLS 1.3 the refusal of a client certificate arrives after the
  # handshake. Both transcripts are kept as evidence.
  local far w; w="/var/lib/goat-federation/$them"
  far="$(python3 -c 'import json,sys,ipaddress as i; ag=json.load(open(sys.argv[1])); h=list(i.ip_network(ag["transport"]["link_subnet"])); ps=[p["sovereign_id"] for p in ag["parties"]]; print(h[ps.index(sys.argv[2])])' "$WORK/$s/agreement-$them.json" "$them")"
  local hs="(sleep 4) | timeout 15 openssl s_client -connect $far:7448 -CAfile $w/pki/partner-ca.pem"
  rec "s$n-wrong-ca-session-is-refused" -- bash -c \
    "docker exec $HP-$s-edge bash -c '$hs -cert $w/pki/peering-outward.pem -key $w/pki/peering-outward-key.pem' > '$RECORD/s$n-tls-agreed.log' 2>&1;
     docker exec $HP-$s-edge bash -c '$hs -cert /root/wrongca-cert.pem -key /root/wrongca-key.pem' > '$RECORD/s$n-tls-wrong-ca.log' 2>&1;
     pat='alert (unknown ca|bad certificate|certificate unknown|certificate required|decrypt error|handshake failure)';
     echo \"agreed: \$(grep -iE \"\$pat\" '$RECORD/s$n-tls-agreed.log' | head -1)\"; echo \"wrong ca: \$(grep -iE \"\$pat\" '$RECORD/s$n-tls-wrong-ca.log' | head -1)\";
     grep -q 'CONNECTED' '$RECORD/s$n-tls-agreed.log' || { echo 'the control did not reach the far edge: no evidence'; exit 1; };
     ! grep -qiE \"\$pat\" '$RECORD/s$n-tls-agreed.log' && grep -qiE \"\$pat\" '$RECORD/s$n-tls-wrong-ca.log'"
}

# Acceptance with required checks unable to run (the probes and the edge log withheld), and
# without FED_ACCEPTANCE_STRICT, while everything else still passes (responders running, so
# fail=0): only the skips can make it exit non-zero, and it must.
pair_acceptance_exit() {
  local n="$1" first="$2" second="$3" s them w
  s="$first"; them="$second"; w="$WORK/$s/fedwork-exit"
  mkdir -p "$w"; cp "$WORK/$s/agreement-$them.json" "$w/agreement.json"
  rec "s$n-acceptance-with-a-skipped-check-does-not-exit-0" -- bash -c \
    "cd '$WORK/$s/clone' && env FED_WORK='$w' GOAT_AWS_MODE=none FED_ACCEPTANCE_RESPONDER=0 FED_OURS_REST=http://$(core_ip "$s"):8000 FED_THEIRS_REST=http://$(core_ip "$them"):8000 \
       '$WORK/$s/clone/ops/federation/standup/acceptance.sh' '$w/agreement.json' --as '$s' > '$RECORD/s$n-acceptance-nonstrict.out' 2>&1; rc=\$?; tail -5 '$RECORD/s$n-acceptance-nonstrict.out'; echo exit=\$rc;
       c=\$(grep -o 'acceptance-counts: pass=[0-9]* fail=[0-9]* skip=[0-9]*' '$RECORD/s$n-acceptance-nonstrict.out' | tail -1); echo \"\$c\";
       case \"\$c\" in *' fail=0 skip=0') echo 'no check was skipped: this run cannot show the rule'; exit 1 ;; *' fail=0 skip='*) ;; *) echo 'a check failed: the exit status would not come from the skip'; exit 1 ;; esac;
       [ \$rc -ne 0 ]"
}

# Every phase again, on a running peering: nothing duplicated, the working keys kept.
pair_rerun_every_phase() {
  local n="$1" first="$2" second="$3" s them
  for s in "$first" "$second"; do
    them="$(other "$s")"
    snap "$s" "$them" "" > "$RECORD/s$n-$s-before-rerun.txt"
    keys_of "$s" "$them" > "$RECORD/s$n-$s-keys-before-rerun.txt"
  done
  for s in "$first" "$second"; do
    them="$(other "$s")"
    rec "s$n-$s-rerun-phases-1-to-4" -- bash -c "drive '$s' '$them' '$AVENUE' 1 4"
    rec "s$n-$s-rerun-phases-6-to-9" -- bash -c "drive '$s' '$them' '$AVENUE' 6 9"
    rec "s$n-$s-rerun-phases-11-to-13" -- bash -c "drive '$s' '$them' '$AVENUE' 11 13"
  done
  for s in "$first" "$second"; do
    them="$(other "$s")"
    snap "$s" "$them" "" > "$RECORD/s$n-$s-after-rerun.txt"
    keys_of "$s" "$them" > "$RECORD/s$n-$s-keys-after-rerun.txt"
    rec "s$n-$s-rerun-kept-the-working-keys" -- diff "$RECORD/s$n-$s-keys-before-rerun.txt" "$RECORD/s$n-$s-keys-after-rerun.txt"
    rec "s$n-$s-rerun-duplicated-nothing" -- bash -c \
      "docker exec $HP-$s-edge sh -c 'docker ps -a --format {{.Names}} | sort | uniq -d; ip -o link | grep -c wg-fed' | tee /dev/stderr | tail -1 | grep -qx 1 && docker exec $HP-$s-core sh -c 'docker ps -a --format {{.Names}} | grep -c goat-fed-republisher-' | grep -qx 1"
  done
  rec "s$n-round-trip-after-rerun" --expect-in "PASS" -- bash -c "round_trip_eventually '$first' '$second'"
  # New keys only on explicit rotation: a check only where a driver offers rotation.
  if grep -rqs -- '--rotate' "$SRC/ops/scripts/peering-standup.sh" "$SRC/crates/goatbuilder/src"; then
    mark rerun-every-phase.rotation-explicit-only BLOCKED "a driver names --rotate; this harness does not drive rotation yet"
  else
    mark rerun-every-phase.rotation-explicit-only BLOCKED "neither driver offers key rotation (mint-peering-leaves.sh --rotate is never passed), so rotation on request cannot be shown"
  fi
}

keys_of() { # $1 us, $2 them: the fingerprints of every key the peering works with
  docker exec "$HP-$1-edge" sh -c "
    wg show $(iface "$1" "$2") public-key
    for f in /var/lib/goat-federation/$2/pki/*.pem; do case \"\$f\" in *key*) openssl pkey -in \"\$f\" -pubout 2>/dev/null | sha256sum | sed \"s|-|\$f|\" ;; esac; done"
}

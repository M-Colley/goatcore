#!/usr/bin/env bash
# Pins the ONE thing the machine-provenance-guard wrapper exists to get right:
# translating the check's exit codes into the live-state-guard contract's, where
# 2 means A SOURCE COULD NOT BE READ and must never be mistaken for clean.
#
# This matters more than it looks. The check grades an unreachable portal as
# `unknown` and still exits 0 — correct for a hand-run tool whose membership
# stage is worth running anyway, wrong for an unattended one. If that 0 reached
# systemd, the guard would go green while seeing nothing, which is precisely the
# failure ADR 1130 exists to fix, reintroduced one layer down.
#
# The tests drive the wrapper against FAKE checks that reproduce the real output
# markers. Each marker is asserted separately, so rewording one in the check
# fails a test here instead of silently degrading a 2 into a 0.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WRAPPER="${ROOT}/ansible/roles/machine-provenance-guard/files/machine-provenance-guard.sh"

fails=0
tmproot="$(mktemp -d)"
trap 'rm -rf "$tmproot"' EXIT

# Build a sandbox whose CHECK is a stub emitting $1 and exiting $2. The stub sits
# at the same repo-shaped path the role installs to, because the wrapper resolves
# it from LIB_DIR — testing it anywhere else would test the sandbox, not the
# wrapper.
run_case() {
  local name="$1" output="$2" check_rc="$3" want_rc="$4" want_metric="$5"
  local box="${tmproot}/${name}"
  mkdir -p "${box}/lib/ops/ci" "${box}/report" "${box}/textfile"
  {
    echo '#!/usr/bin/env bash'
    printf 'cat <<%s\n%s\n%s\n' 'STUBEOF' "$output" 'STUBEOF'
    echo "exit ${check_rc}"
  } > "${box}/lib/ops/ci/check-node-class-membership.sh"
  chmod +x "${box}/lib/ops/ci/check-node-class-membership.sh"

  local got_rc=0
  REPORT_DIR="${box}/report" TEXTFILE_DIR="${box}/textfile" LIB_DIR="${box}/lib" \
    bash "$WRAPPER" >/dev/null 2>&1 || got_rc=$?

  if [ "$got_rc" != "$want_rc" ]; then
    echo "FAIL ${name}: wrapper exited ${got_rc}, want ${want_rc}"
    fails=$((fails + 1))
  fi

  local metric="${box}/textfile/machine_provenance_guard.prom"
  if [ "$want_metric" = "yes" ] && [ ! -f "$metric" ]; then
    echo "FAIL ${name}: expected a metric file and there is none"
    fails=$((fails + 1))
  fi
  if [ "$want_metric" = "no" ] && [ -f "$metric" ]; then
    echo "FAIL ${name}: metric was stamped over a run that could not read its sources"
    fails=$((fails + 1))
  fi
  if [ ! -f "${box}/report/last-run.txt" ]; then
    echo "FAIL ${name}: no report written — every run must leave evidence"
    fails=$((fails + 1))
  fi
}

CLEAN='mint provenance (4 gear-class peers):
  aligned           4/4
  pending-reconcile 0/4
  violation         0/4
  unknown           0/4

OK: 31 peers — no gear wearing a person role, no person wearing a
    gear class, nothing unclassified.'

VIOLATION='mint provenance (4 gear-class peers):
  aligned           3/4
  pending-reconcile 0/4
  violation         1/4
  unknown           0/4
  FAIL: violations present under PROVENANCE_ENFORCE=1 — a peer wearing a
  gear class with no registry custody edge did not come through the mint.'

# --- the contract ------------------------------------------------------------
run_case clean-read           "$CLEAN"                                                  0 0 yes
run_case violation-enforced   "$VIOLATION"                                              1 1 yes

# Every "could not read" marker maps to 2, whatever the check exited with.
run_case portal-unreachable \
  'mint provenance (4 gear-class peers):
  portal unreachable or /api/machines error — every gear peer grades UNKNOWN
  aligned           0/4
  pending-reconcile 0/4
  violation         0/4
  unknown           4/4'                                                                0 2 no
run_case portal-creds-missing \
  'mint provenance: SKIPPED — PORTAL_URL / PORTAL_OPERATOR_KEY not set'                 0 2 no
run_case mesh-unreadable \
  'FAIL: could not read https://netbird.example/api/peers — refusing to pass on an unread mesh' \
                                                                                        1 2 no
run_case taxonomy-missing \
  'FAIL: missing /usr/local/lib/goat/provenance-guard/ops/ansible/netbird_acl_taxonomy.yml — scope prefixes are sourced from the taxonomy' \
                                                                                        1 2 no
run_case pyyaml-missing \
  'FAIL: python3 yaml module not available (pip install pyyaml) — scope'                1 2 no
run_case no-site-prefix \
  'FAIL: no site_prefix values found in the taxonomy — cannot strip scopes'             1 2 no

# PARTIAL blindness is still blindness. The portal answered, most peers graded,
# and some did not — publishing that as a clean run would be a lie about
# coverage rather than about state.
run_case partial-unknown \
  'mint provenance (4 gear-class peers):
  aligned           3/4
  pending-reconcile 0/4
  violation         0/4
  unknown           1/4'                                                                0 2 no

# Report-only posture: violations exist, the check exits 0 because enforcement is
# off. That is standing debt, not a regression — the contract says never fail on
# a backlog, so the unit must stay green and the metric must still publish the
# count somebody works down.
run_case violations-report-only \
  'mint provenance (4 gear-class peers):
  aligned           3/4
  pending-reconcile 0/4
  violation         1/4
  unknown           0/4
  report-only: violations present; set PROVENANCE_ENFORCE=1 to fail on them'            0 0 yes

# --- the census legs ------------------------------------------------------------
# With CENSUS_ENABLED=1 the wrapper also runs ops/scripts/host-census-reconcile.py
# from LIB_DIR. Its exit joins the same contract: 0 nothing undeclared, 1 an
# undeclared machine (a failure only under PROVENANCE_ENFORCE=1, standing debt
# otherwise), anything else a source it could not read, which is a 2.
census_case() {
  local name="$1" census_rc="$2" enforce="$3" want_rc="$4" want_metric="$5"
  local box="${tmproot}/${name}"
  mkdir -p "${box}/lib/ops/ci" "${box}/lib/ops/scripts" "${box}/report" "${box}/textfile"
  {
    echo '#!/usr/bin/env bash'
    printf 'cat <<%s\n%s\n%s\n' 'STUBEOF' "$CLEAN" 'STUBEOF'
    echo "exit 0"
  } > "${box}/lib/ops/ci/check-node-class-membership.sh"
  chmod +x "${box}/lib/ops/ci/check-node-class-membership.sh"
  if [ "$census_rc" != "missing" ]; then
    # The stub writes the --report and --prom it is handed, as the real one does
    # on a run that read its sources, and records its arguments.
    cat > "${box}/lib/ops/scripts/host-census-reconcile.py" <<STUBEOF
import sys
a = sys.argv[1:]
open("${box}/census-args", "w").write(" ".join(a))
if ${census_rc} in (0, 1):
    open(a[a.index("--prom") + 1], "w").write('machine_provenance_guard_undeclared{kind="mesh_peer"} ${census_rc}\n')
    open(a[a.index("--report") + 1], "w").write('{"read": true}')
print("census stub exit ${census_rc}")
sys.exit(${census_rc})
STUBEOF
  fi

  local got_rc=0
  REPORT_DIR="${box}/report" TEXTFILE_DIR="${box}/textfile" LIB_DIR="${box}/lib" \
    PROVENANCE_ENFORCE="$enforce" CENSUS_ENABLED=1 CENSUS_GOATNET=zagros CENSUS_INFRA_GROUP=ZAGROS-INFRA \
    CENSUS_DECLARED="${box}/declared.json" CENSUS_SPOCK_HOST=100.127.1.10 CENSUS_SPOCK_USER=replicator \
    CENSUS_SPOCK_DBS="netbird kratos" \
    bash "$WRAPPER" >/dev/null 2>&1 || got_rc=$?

  if [ "$got_rc" != "$want_rc" ]; then
    echo "FAIL census ${name}: wrapper exited ${got_rc}, want ${want_rc}"
    fails=$((fails + 1))
  fi
  local metric="${box}/textfile/machine_provenance_guard.prom"
  if [ "$want_metric" = "yes" ] && ! grep -q '^machine_provenance_guard_undeclared{kind="mesh_peer"}' "$metric" 2>/dev/null; then
    echo "FAIL census ${name}: the census series are not in the guard's metric file"
    fails=$((fails + 1))
  fi
  if [ "$want_metric" = "no" ] && [ -f "$metric" ]; then
    echo "FAIL census ${name}: metric was stamped over a run whose census could not read"
    fails=$((fails + 1))
  fi
  if ! grep -q '^# census (exit' "${box}/report/last-run.txt" 2>/dev/null; then
    echo "FAIL census ${name}: the report carries no census section"
    fails=$((fails + 1))
  fi
  if [ "$census_rc" = 0 ] && ! grep -q -- '--spock-db netbird --spock-db kratos' "${box}/census-args"; then
    echo "FAIL census ${name}: the census was not handed each Spock database: $(cat "${box}/census-args")"
    fails=$((fails + 1))
  fi
}

census_case census-clean             0       0 0 yes
census_case census-undeclared-report 1       0 0 yes
census_case census-undeclared-enforced 1     1 1 yes
census_case census-source-unreadable 2       0 2 no
census_case census-declared-unread   3       0 2 no
census_case census-script-missing    missing 0 2 no

# Census off: a census report left from an earlier run is removed, so the
# console never shows a report from a leg that no longer runs.
off="${tmproot}/census-off"
mkdir -p "${off}/lib/ops/ci" "${off}/report" "${off}/textfile"
printf '#!/usr/bin/env bash\nexit 0\n' > "${off}/lib/ops/ci/check-node-class-membership.sh"
chmod +x "${off}/lib/ops/ci/check-node-class-membership.sh"
echo '{"read": true}' > "${off}/report/census.json"
REPORT_DIR="${off}/report" TEXTFILE_DIR="${off}/textfile" LIB_DIR="${off}/lib" bash "$WRAPPER" >/dev/null 2>&1
if [ -f "${off}/report/census.json" ]; then
  echo "FAIL census-off: a census report outlived the census leg"
  fails=$((fails + 1))
fi

if [ "$fails" -eq 0 ]; then
  echo "OK: machine-provenance-guard wrapper — exit-code contract holds across 17 cases"
  echo "    (clean, enforced violation, 6 unreadable markers, partial unknown, report-only,"
  echo "     and 7 census cases: clean, undeclared report-only and enforced, 3 unreadable, off)"
  exit 0
fi
echo "${fails} failure(s)" >&2
exit 1

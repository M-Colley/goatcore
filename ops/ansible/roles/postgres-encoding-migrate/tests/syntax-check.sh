#!/usr/bin/env bash
# Parse-only checks for postgres-encoding-migrate; no containers. Run in CI by
# .github/workflows/ansible-syntax-check.yml. The functional test is
# run-test.sh (Docker).
#
#   1. --syntax-check of the playbook;
#   2. every tasks file imported statically, so its task keywords parse
#      (the playbook includes them dynamically, which --syntax-check skips);
#   3. pg-utf8-stream.py: scan, filter and repair on a fixed input;
#   4. pg-restore-owners.py: the restore plan of a fixed archive listing.

set -euo pipefail
cd "$(dirname "$0")"
ANS="$(cd ../../.. && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export ANSIBLE_CONFIG="$ANS/ansible.cfg"

printf '[g]\nh ansible_connection=local\n' > "$TMP/inv.ini"

echo "[syntax-check] playbook"
( cd "$ANS" && ansible-playbook -i "$TMP/inv.ini" postgres-encoding-migrate.yml --syntax-check -e migrate_groups=g )

echo "[syntax-check] every tasks file, imported statically"
{
  echo '- hosts: g'
  echo '  gather_facts: false'
  echo '  tasks:'
  for f in ../tasks/*.yml; do
    echo "    - ansible.builtin.import_role: {name: postgres-encoding-migrate, tasks_from: $(basename "$f")}"
  done
} > "$ANS/.pem-syntax-$$.yml"
trap 'rm -rf "$TMP" "$ANS/.pem-syntax-$$.yml"' EXIT
( cd "$ANS" && ansible-playbook -i "$TMP/inv.ini" ".pem-syntax-$$.yml" --syntax-check )

echo "[syntax-check] pg-utf8-stream.py"
T=../files/pg-utf8-stream.py
python3 -m py_compile "$T"
printf "SET client_encoding = 'SQL_ASCII';\nCREATE DATABASE d WITH TEMPLATE = template0 ENCODING = 'SQL_ASCII' LOCALE = 'C';\nCOPY public.t (id, v) FROM stdin;\n1\tcaf\xc3\xa9\n2\tet\xe9\n\\\\.\n" > "$TMP/in.sql"
set +e
python3 "$T" scan --label t < "$TMP/in.sql" > "$TMP/scan.json"; rc=$?
set -e
[[ $rc == 3 ]] || { echo "scan: want exit 3, got $rc"; exit 1; }
python3 - "$TMP/scan.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
assert not r["ok"], r
assert r["invalid"]["public.t"]["rows"] == 1, r
assert r["invalid"]["public.t"]["samples"][0]["first_field"] == "2", r
EOF
if python3 "$T" filter < "$TMP/in.sql" > /dev/null 2>&1; then echo "filter: passed an invalid byte"; exit 1; fi
python3 "$T" filter --repair latin1 < "$TMP/in.sql" > "$TMP/out.sql"
grep -q "^SET client_encoding = 'UTF8';$" "$TMP/out.sql"
grep -q "ENCODING = 'UTF8' LOCALE = 'C';$" "$TMP/out.sql"
grep -q "$(printf '^1\tcaf\xc3\xa9$')" "$TMP/out.sql"
grep -q "$(printf '^2\tet\xc3\xa9$')" "$TMP/out.sql"
python3 "$T" scan < "$TMP/out.sql" > /dev/null

echo "[syntax-check] pg-restore-owners.py"
O=../files/pg-restore-owners.py
python3 -m py_compile "$O"
mkdir "$TMP/plan"
cat > "$TMP/plan/all.toc" <<'TOC'
;
; Selected TOC Entries:
;
219; 1255 16387 FUNCTION public f_ok(integer) store_login
216; 1259 16394 TABLE public split store_login
218; 1259 16412 TABLE public kept postgres
3435; 0 16412 TABLE DATA public kept postgres
3432; 0 16388 TABLE DATA public checked store_login
3433; 0 16394 TABLE DATA public split store_login
3283; 2606 16393 CONSTRAINT public checked checked_pkey store_login
3281; 2606 16402 CHECK CONSTRAINT public split split_row store_login
3290; 0 0 COMMENT public CONSTRAINT split_row store_login
3287; 1259 16415 INDEX public kept_x postgres
3288; 2606 16406 FK CONSTRAINT public other other_id_fkey store_login
TOC
printf '219; x\n216; x\n218; x\n' > "$TMP/plan/pre-data.toc"
printf '3435; x\n3432; x\n3433; x\n' > "$TMP/plan/data.toc"
printf '3283; x\n3281; x\n3287; x\n3288; x\n' > "$TMP/plan/post-data.toc"
python3 "$O" plan "$TMP/plan"
[[ "$(cat "$TMP/plan/plan.txt")" == "$(printf '00 postgres\n01 postgres\n02 store_login\n03 postgres\n04 store_login')" ]] \
  || { echo "plan: $(cat "$TMP/plan/plan.txt")"; exit 1; }
[[ "$(cut -d';' -f1 "$TMP/plan/02.list" | tr '\n' ' ')" == "3432 3433 3283 3281 3290 " ]] \
  || { echo "group 02: $(cat "$TMP/plan/02.list")"; exit 1; }
[[ "$(cut -d';' -f1 "$TMP/plan/00.list" | tr '\n' ' ')" == "219 216 218 " ]] || { echo "group 00: $(cat "$TMP/plan/00.list")"; exit 1; }
sed 's/ store_login$/ "x postgres"/' "$TMP/plan/all.toc" > "$TMP/plan/all.toc.new"
mv "$TMP/plan/all.toc.new" "$TMP/plan/all.toc"
if python3 "$O" plan "$TMP/plan" 2>/dev/null; then echo "plan: took an owner that is not a plain role name"; exit 1; fi

echo "[syntax-check] PASS"

#!/usr/bin/env bats
#
# ops/scripts/offload-to-cold.sh against stand-in ssh, scp, sudo, docker and
# mc. The stand-in object store is a directory: current objects are files
# under $STORE/<alias>/<bucket>/, and a bucket's versioned listing (what
# `mc ls --versions` prints) is $STORE/<alias>/<bucket>.versions.ndjson.
# Remote commands run on this machine; no MinIO and no host is reached.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
SCRIPT="$REPO_ROOT/ops/scripts/offload-to-cold.sh"

setup() {
  export STORE="$BATS_TEST_TMPDIR/store"
  # The script stages files under /tmp by dataset id; a unique id per test
  # keeps parallel runs apart.
  DATASET="bats-$$-${BATS_TEST_NUMBER}"
  TARGET="$STORE/local/${DATASET}-cold-storage"
  mkdir -p "$BATS_TEST_TMPDIR/bin" "$STORE/local/audit-integrity" "$TARGET"

  cat > "$BATS_TEST_TMPDIR/bin/ssh" <<'SH'
#!/usr/bin/env bash
# ssh [-o opt]... host command...: run the command here, as the remote shell would.
while [ $# -gt 0 ]; do
  case "$1" in
    -o) shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
shift
exec bash -c "$*"
SH

  cat > "$BATS_TEST_TMPDIR/bin/scp" <<'SH'
#!/usr/bin/env bash
# scp [-q] file... host:dir/: copy into dir on this machine; fails if dir is missing.
args=()
for a in "$@"; do [ "$a" = "-q" ] || args+=("$a"); done
n=${#args[@]}
dest="${args[$((n - 1))]#*:}"
[ -d "$dest" ] || exit 1
i=0
while [ $i -lt $((n - 1)) ]; do cp "${args[$i]}" "$dest" || exit 1; i=$((i + 1)); done
SH

  cat > "$BATS_TEST_TMPDIR/bin/sudo" <<'SH'
#!/usr/bin/env bash
exec "$@"
SH

  cat > "$BATS_TEST_TMPDIR/bin/docker" <<'SH'
#!/usr/bin/env bash
# docker exec [-i] [-u <user>] <container> cmd...: run cmd here; <user> is
# written to $STORE/exec-users with the command. The image's sh is run as
# bash, which has pipefail on every Bash this suite runs on.
# docker cp <file> <container>:<dir>: copy into <dir> here.
case "$1" in
  exec)
    shift
    [ "$1" = "-i" ] && shift
    if [ "$1" = "-u" ]; then user="$2"; shift 2; echo "$user ${*:2}" >> "$STORE/exec-users"; fi
    shift
    if [ "$1" = "sh" ]; then shift; exec bash "$@"; fi
    exec "$@" ;;
  cp) exec cp "$2" "${3#*:}" ;;
  *) echo "docker stand-in: unexpected $*" >&2; exit 64 ;;
esac
SH

  cat > "$BATS_TEST_TMPDIR/bin/mc" <<'SH'
#!/usr/bin/env bash
# The mc subcommands offload-to-cold.sh uses, over the directory store.
json=0; versions=0; recursive=0; rest=()
for a in "$@"; do
  case "$a" in
    --json) json=1 ;;
    --versions) versions=1 ;;
    --recursive) recursive=1 ;;
    --preserve|--overwrite) ;;
    *) rest+=("$a") ;;
  esac
done
cmd="${rest[0]}"
case "$cmd" in
  alias)
    printf '{"status":"success","alias":"%s","URL":"https://minio.example.org:9000"}\n' "${rest[2]}" ;;
  ls)
    path="$STORE/${rest[1]}"
    [ -d "$path" ] || exit 1
    [ "$json" = 1 ] || exit 0
    if [ "$versions" = 1 ]; then
      cat "$path.versions.ndjson"
    else
      python3 - "$path" <<'PY'
import hashlib, json, os, sys
root = sys.argv[1]
for d, _, files in sorted(os.walk(root)):
    for f in sorted(files):
        p = os.path.join(d, f)
        size = os.path.getsize(p)
        md5 = hashlib.md5(open(p, "rb").read()).hexdigest()
        # A multipart upload's ETag is not an MD5 of the object: it has a "-<parts>" suffix.
        etag = md5 if size < 16 * 1024 * 1024 else md5[:32] + "-2"
        print(json.dumps({"status": "success", "type": "file", "size": size,
                          "key": os.path.relpath(p, root), "etag": etag}))
PY
    fi ;;
  stat) [ -f "$STORE/${rest[1]}" ] ;;
  cat) cat "$STORE/${rest[1]}" ;;
  mirror)
    mkdir -p "$STORE/${rest[2]}"
    cp -R "$STORE/${rest[1]}/." "$STORE/${rest[2]}/" ;;
  cp)
    # MC_FAIL_CP_TO=<path>: the upload to that path fails, as an interrupted run would.
    [ "${rest[2]}" = "${MC_FAIL_CP_TO:-}" ] && exit 1
    mkdir -p "$(dirname "$STORE/${rest[2]}")"
    cp "${rest[1]}" "$STORE/${rest[2]}" ;;
  retention)
    # MC_FAIL_RETENTION_ON=<path>: setting retention on that path fails.
    [ "${rest[4]}" = "${MC_FAIL_RETENTION_ON:-}" ] && exit 1
    exit 0 ;;
  *) echo "mc stand-in: unexpected $*" >&2; exit 64 ;;
esac
SH
  chmod +x "$BATS_TEST_TMPDIR/bin/"*
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"
}

teardown() {
  rm -rf "/tmp/cold-offload-${DATASET}" "/tmp/${DATASET}.json" "/tmp/${DATASET}.objects.ndjson" \
    "/tmp/${DATASET}.listing.ndjson" "/tmp/${DATASET}.digests"
}

offload() {
  run bash "$SCRIPT" --ssh-host operator@100.127.0.10 --source-bucket audit-integrity \
    --dataset-id "$DATASET" --operator tester --reason "bats" "$@"
}

manifest_field() {
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d[sys.argv[2]][sys.argv[3]])' \
    "$TARGET/manifests/${DATASET}.json" "$1" "$2"
}

# Source: k/a holds two versions; k/gone was deleted (one version under a
# delete marker); k/big is a single multipart-sized object.
seed_versioned_source() {
  local src="$STORE/local/audit-integrity"
  mkdir -p "$src/k"
  printf 'two' > "$src/k/a"
  head -c 17000000 /dev/urandom > "$src/k/big"
  cat > "$src.versions.ndjson" <<'JSON'
{"status":"success","type":"file","size":3,"key":"k/a","etag":"b8a9f715dbb64fd5c56e7783c6820a61","versionId":"v2","versionOrdinal":2}
{"status":"success","type":"file","size":3,"key":"k/a","etag":"f97c5d29941bfb1b2fdab0874906ab82","versionId":"v1","versionOrdinal":1}
{"status":"success","type":"file","size":17000000,"key":"k/big","etag":"a056c527413cf6377b43f48b79ea4190-2","versionId":"v1","versionOrdinal":1}
{"status":"success","type":"file","size":0,"key":"k/gone","etag":"","versionId":"v2","versionOrdinal":2,"isDeleteMarker":true}
{"status":"success","type":"file","size":3,"key":"k/gone","etag":"f97c5d29941bfb1b2fdab0874906ab82","versionId":"v1","versionOrdinal":1}
JSON
}

@test "the manifest records the source's object, version and delete-marker counts" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "$(manifest_field source object_count)" = 2 ]
  [ "$(manifest_field source version_count)" = 4 ]
  [ "$(manifest_field source delete_marker_count)" = 1 ]
  [ "$(manifest_field archive object_count)" = 2 ]
  [ "$(manifest_field archive total_bytes)" = 17000003 ]
  [[ "$output" == *"not in the archive: 2 noncurrent version(s) and 1 delete marker(s) of the source"* ]]
}

@test "each ledger row's sha256 is the SHA-256 of the archived bytes, not the ETag" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  ledger="$TARGET/manifests/${DATASET}.objects.ndjson"
  [ "$(wc -l < "$ledger" | tr -d ' ')" = 2 ]
  for key in k/a k/big; do
    want=$(shasum -a 256 "$TARGET/$key" | awk '{print $1}')
    got=$(python3 -c 'import json,sys
for l in open(sys.argv[1]):
    r = json.loads(l)
    if r["key"] == sys.argv[2]:
        print(r["sha256"])' "$ledger" "$key")
    [ "$got" = "$want" ] || { echo "$key: ledger $got, bytes $want"; false; }
  done
  run grep -c etag "$ledger"
  [ "$output" = 0 ]
}

@test "a second run without --allow-extend reads the stored count and completes" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"manifest source.object_count = 2"* ]]
  [[ "$output" == *"No drift."* ]]
}

@test "a second run refuses a source that gained objects since the manifest" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  printf 'new' > "$STORE/local/audit-integrity/k/new"
  offload
  [ "$status" -eq 3 ]
  [[ "$output" == *"REFUSED: source bucket has new objects"* ]]
}

@test "a manifest written before the source counts is read from coverage.object_count" {
  seed_versioned_source
  mkdir -p "$TARGET/manifests"
  printf '{"schema_version": 1, "source": {"bucket": "audit-integrity"}, "coverage": {"object_count": 2}}\n' \
    > "$TARGET/manifests/${DATASET}.json"
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"manifest source.object_count = 2"* ]]
  [ "$(manifest_field source version_count)" = 4 ]
}

@test "the manifest is schema version 2, also after a re-run over a version 1 manifest" {
  seed_versioned_source
  mkdir -p "$TARGET/manifests"
  printf '{"schema_version": 1, "source": {"bucket": "audit-integrity"}, "coverage": {"object_count": 2}}\n' \
    > "$TARGET/manifests/${DATASET}.json"
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  run python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["schema_version"])' "$TARGET/manifests/${DATASET}.json"
  [ "$output" = 2 ]
}

@test "a run that stops before the manifest upload leaves the earlier manifest current" {
  seed_versioned_source
  mkdir -p "$TARGET/manifests"
  printf '{"schema_version": 1, "source": {"bucket": "audit-integrity"}, "coverage": {"object_count": 2}}\n' \
    > "$TARGET/manifests/${DATASET}.json"
  MC_FAIL_CP_TO="local/${DATASET}-cold-storage/manifests/${DATASET}.json" offload
  [ "$status" -ne 0 ]
  run python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["schema_version"])' "$TARGET/manifests/${DATASET}.json"
  [ "$output" = 1 ]
  [ -f "$TARGET/manifests/${DATASET}.objects.ndjson" ]
}

@test "a run that cannot lock the ledger does not upload the manifest" {
  seed_versioned_source
  mkdir -p "$TARGET/manifests"
  printf '{"schema_version": 1, "source": {"bucket": "audit-integrity"}, "coverage": {"object_count": 2}}\n' \
    > "$TARGET/manifests/${DATASET}.json"
  MC_FAIL_RETENTION_ON="local/${DATASET}-cold-storage/manifests/${DATASET}.objects.ndjson" offload
  [ "$status" -ne 0 ]
  run python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["schema_version"])' "$TARGET/manifests/${DATASET}.json"
  [ "$output" = 1 ]
}

@test "the two printed check commands work for a key that contains a space" {
  seed_versioned_source
  printf 'odd' > "$STORE/local/audit-integrity/k/with space"
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  digest_cmd=$(printf '%s\n' "$output" | grep 'shasum -a 256$' | sed 's|<key>|k/with space|')
  row_cmd=$(printf '%s\n' "$output" | grep 'objects.ndjson.*| grep' | sed 's|<key>|k/with space|')
  [ -n "$digest_cmd" ] && [ -n "$row_cmd" ]
  want=$(printf 'odd' | shasum -a 256 | awk '{print $1}')
  got=$(bash -o pipefail -c "$digest_cmd" | awk '{print $1}')
  [ "$got" = "$want" ] || { echo "printed command gave $got, bytes $want"; false; }
  run bash -o pipefail -c "$row_cmd"
  [ "$status" -eq 0 ]
  [[ "$output" == *"$want"* ]]
}

@test "the files staged in the container are removed as root" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -qxF "0 rm -f /tmp/${DATASET}.json /tmp/${DATASET}.objects.ndjson" "$STORE/exec-users"
}

@test "every script named under Next: exists in the repository" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  next="${output#*Next:}"
  [ "$next" != "$output" ]
  for s in $(printf '%s\n' "$next" | grep -oE '[A-Za-z0-9_./-]+\.sh' | sort -u); do
    [ -f "$(dirname "$SCRIPT")/$(basename "$s")" ] || { echo "named but missing: $s"; false; }
  done
}

@test "a lock mode other than GOVERNANCE is refused before any bucket is touched" {
  seed_versioned_source
  rmdir "$TARGET"
  offload --object-lock COMPLIANCE
  [ "$status" -eq 2 ]
  [[ "$output" == *"--object-lock must be GOVERNANCE, got COMPLIANCE"* ]]
  [ ! -e "$TARGET" ]
}

@test "the manifest records GOVERNANCE when no lock mode is given" {
  seed_versioned_source
  offload
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "$(manifest_field object_lock mode)" = GOVERNANCE ]
}

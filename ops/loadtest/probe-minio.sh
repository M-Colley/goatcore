#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# probe-minio.sh — measure the MinIO sink (the durable tier).
#
# Walks the ephemeral bucket, parses the audit-subscriber's NDJSON batch
# objects, and answers the two persistence questions for the durable tier:
#
#   - complete copies?  distinct stored seq / published seq.
#   - observed->stored delay?  per event: (object-PUT time) - (the record's
#     `ts`). `ts` is when the subscriber observed the sample; the object-PUT
#     time is the object's LastModified, when the batch landed in storage.
#     The load generator reports the publish latency before that.
#
# Reads only — never mutates the bucket. Requires mc + jq.
#
# Usage: probe-minio.sh <run-id> <sent>
# Output: per-event lag JSONL on stdout, then one summary object.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib-loadtest.sh
source "${HERE}/lib-loadtest.sh"

run_id="${1:?run-id required}"
sent="${2:?sent count required}"
bucket_ref="${LOADTEST_MC_ALIAS}/${LOADTEST_BUCKET}"

command -v mc >/dev/null 2>&1 || loadtest::die "mc (MinIO client) not found"
command -v jq >/dev/null 2>&1 || loadtest::die "jq not found"

# ISO 8601, with or without a fraction and a zone offset -> epoch milliseconds.
# The fraction is kept: dropping it moves a delay by up to a second. A time in
# another form gives null: the sample counts as stored, and has no delay.
# shellcheck disable=SC2016
JQ_MS='
  def parsed:
    capture("^(?<t>[0-9-]+T[0-9:]+)(\\.(?<f>[0-9]+))?(?<z>Z|[+-][0-9]{2}:[0-9]{2})$")
    | ((.t + "Z") | fromdateiso8601) as $s
    | (((.f // "") + "000")[0:3] | tonumber) as $f
    | (if .z == "Z" then 0
       else (.z[1:3] | tonumber) * 3600 + (.z[4:6] | tonumber) * 60 end) as $o
    | ($s - (if .z[0:1] == "-" then -$o else $o end)) * 1000 + $f;
  def ms: try ([parsed] | first) catch null;
'

tmp_seqs="$(mktemp)"; tmp_bad="$(mktemp)"; trap 'rm -f "$tmp_seqs" "$tmp_bad"' EXIT

# List objects (JSON) so we get each object's LastModified.
mc ls --recursive --json "$bucket_ref" 2>/dev/null | jq -rc "$JQ_MS"'select(.type=="file") | [.key, (.lastModified | ms)] | @tsv' \
| while IFS=$'\t' read -r objkey obj_ms; do
    # Each object is NDJSON: one audit record per line. seq is the trailing
    # path segment of key_expr; only this run's records count.
    mc cat "${bucket_ref}/${objkey}" 2>/dev/null | jq -rc --arg run "$run_id" "$JQ_MS"'
      select((.key_expr // "") | test("/" + $run + "/[0-9]+$"))
      | (.key_expr | capture("/(?<seq>[0-9]+)$") | .seq | tonumber) as $seq
      | [$seq, (.ts | ms)] | @tsv
    ' 2>/dev/null | while IFS=$'\t' read -r seq seen_ms; do
        echo "$seq" >> "$tmp_seqs"
        if ! [[ "$seen_ms" =~ ^[0-9]+$ && "$obj_ms" =~ ^[0-9]+$ ]]; then
          echo "$seq" >> "$tmp_bad"
          continue
        fi
        printf '{"probe":"minio","kind":"lag","seq":%s,"observed_ns":%s,"obj_ns":%s,"lag_ns":%s}\n' \
          "$seq" "$(( seen_ms * 1000000 ))" "$(( obj_ms * 1000000 ))" "$(( (obj_ms - seen_ms) * 1000000 ))"
      done
  done

# Summary: distinct seq vs sent.
distinct=$(sort -un "$tmp_seqs" | wc -l | tr -d ' ')
min_seq=$(sort -un "$tmp_seqs" | head -1)
max_seq=$(sort -un "$tmp_seqs" | tail -1)
unreadable=$(sort -un "$tmp_bad" | wc -l | tr -d ' ')
[[ "$unreadable" == 0 ]] || loadtest::log "$unreadable stored sample(s) carry a time this probe cannot read; they have no delay"
completeness=$(awk -v d="$distinct" -v s="$sent" 'BEGIN{ if (s>0) printf "%.6f", d/s; else print "null" }')
printf '{"probe":"minio","kind":"completeness","ts_ns":%s,"run_id":"%s","stored_distinct":%s,"sent":%s,"min_seq":%s,"max_seq":%s,"completeness":%s,"unreadable_times":%s}\n' \
  "$(date +%s%N)" "$run_id" "${distinct:-0}" "$sent" "${min_seq:-0}" "${max_seq:-0}" "$completeness" "$unreadable"

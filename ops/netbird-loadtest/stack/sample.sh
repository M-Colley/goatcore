#!/usr/bin/env bash
# ops/netbird-loadtest/stack/sample.sh <out> <interval_s> — sample the stack
# until killed. One row per interval, so the record grows by a bounded amount
# (about 100 bytes a row; an hour at 5 s is under 100 KB).
#
# stack.tsv columns: unix time; CPU % and memory MiB of signal and management
# (docker stats, against their 1-CPU / 512 MiB limits); bytes received and sent
# by the signal and management containers (their eth0 counters); signal-server
# connected peers and messages forwarded (its Prometheus counters).
# signal-metrics.tsv: every signal_server_* sample, one line per metric per row.
set -u
out="$1" iv="$2"
cid_s="$(sudo -n docker inspect -f '{{.State.Pid}}' pqc-signal-a)"
cid_m="$(sudo -n docker inspect -f '{{.State.Pid}}' pqc-management-a)"
netdev() { sudo -n nsenter -t "$1" -n cat /proc/net/dev | awk '$1=="eth0:"{print $2"\t"$10}'; }
echo -e "t\tsig_cpu\tsig_mem_mib\tmgmt_cpu\tmgmt_mem_mib\tsig_rx\tsig_tx\tmgmt_rx\tmgmt_tx\tsig_peers\tsig_forwarded" > "$out/stack.tsv"
: > "$out/signal-metrics.tsv"
while :; do
  t=$(date +%s)
  stats="$(sudo -n docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' pqc-signal-a pqc-management-a 2>/dev/null)"
  mem() { echo "$stats" | awk -v n="$1" '$1==n{m=$3; u=m; gsub(/[0-9.]/,"",u); gsub(/[A-Za-z]/,"",m); f=(u=="GiB")?1024:(u=="KiB")?1/1024:1; printf "%.1f", m*f}'; }
  cpu() { echo "$stats" | awk -v n="$1" '$1==n{gsub(/%/,"",$2); print $2}'; }
  metrics="$(curl -s -m 3 http://127.0.0.1:9090/metrics | grep '^signal_server_' || true)"
  echo "$metrics" | sed "s/^/$t\t/" >> "$out/signal-metrics.tsv"
  peers="$(echo "$metrics" | awk '$1 ~ /^signal_server_connected_peers/{s+=$2} END{print s+0}')"
  fwd="$(echo "$metrics" | awk '$1 ~ /^signal_server_forward_sent_total/{s+=$2} END{print s+0}')"
  echo -e "$t\t$(cpu pqc-signal-a)\t$(mem pqc-signal-a)\t$(cpu pqc-management-a)\t$(mem pqc-management-a)\t$(netdev "$cid_s")\t$(netdev "$cid_m")\t$peers\t$fwd" >> "$out/stack.tsv"
  sleep "$iv"
done

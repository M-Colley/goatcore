# Prints `nft -s list table inet goat_host_firewall` without the elements of the SSH
# limit's dynamic sets (ssh_rate_v4, ssh_rate_v6): they fill as connections arrive and
# expire, so they are state, not ruleset. Used by tasks/apply.yml for the loaded-table
# hash, and by the tests that compare loaded tables.
/^[[:space:]]*set ssh_rate_v[46] [{]/ {s=1}
s && /^[[:space:]]*elements = [{]/ {e=1}
!e {print}
e && /[}]/ {e=0; next}
s && /^[[:space:]]*[}][[:space:]]*$/ {s=0}

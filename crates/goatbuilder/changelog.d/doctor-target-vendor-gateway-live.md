---
heading: For someone deploying
title: "Added: doctor --target vendor-gateway --live reads each vendor gateway"
---

`goatbuilder doctor --target vendor-gateway --site <site> --live` now reads each
machine of the type and says, for each bridge its `vendor_bridges` names, whether
the bridge is installed and running as the play made it: the version current
under `/opt/vendor-bridges/<bridge>` is the version of its release in place,
`/etc/vendor-bridges/<bridge>.yml`, `fabric.json5` and `<bridge>.env` are root's
with group `vendor-bridges` and mode 640, and `vendor-bridges-<bridge>.service` is
enabled, active and running as the user `vendor-bridges`. A machine whose `vendor_bridges`
names no bridge fails (GB-469). It changes nothing on the machine. A fact it cannot
read is reported as UNKNOWN, never as a pass. Without `--live` the row says what
`--live` would read.

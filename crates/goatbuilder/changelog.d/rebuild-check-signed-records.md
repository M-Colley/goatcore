---
heading: For someone deploying
title: Changed: goatbuilder rebuild-check reads the workstation, offline-CA and token records
---

`goatbuilder rebuild-check --mode eviction` now takes `--compromised-since <TIME>` and `--scope <SITE,...>` (both required) and three signed records: `--workstation <file>` (the administrative workstation, signed by its operator), `--ca-custody <file>` (the offline CA's custody, signed by its custodian) and `--token-statement <file>`, once per approver. Each is a JSON file signed beside it with `ssh-keygen -Y sign` by a person on `goatnet_rebuild_approvers`, in its own namespace; each must name this eviction's scope and `compromised_since` and be made after it. The offline-CA and workstation rows are now built and pass on a record that holds; the workstation record must name the SHA-256 of the goatbuilder running the check, which must be a binary the release row verified. The approvers row fails without every approver's token statement, and on an empty approver list. The images and configuration-commit rows and the approver list's history are not built yet, so the check still refuses. Design: `docs/design/phoenix-root-of-trust.md` §5.

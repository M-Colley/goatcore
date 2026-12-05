---
heading: For someone deploying
title: "Changed: join-node refuses a network-jump machine whose group lacks the goatnet's SPIRE images"
---
A network-jump machine's SPIRE agent, installed in phase 13, reads the goatnet's `spire_server_image` and `spire_agent_image`. They reach the machine only through its group's `pins.yml`, which `goatbuilder pins` writes for a member group of the goatnet. `join-node --class network-jump` now refuses a machine without them before any phase (GB-414), naming the membership and the pins step. Before, phase 13 stopped with "'spire_server_image' is undefined".

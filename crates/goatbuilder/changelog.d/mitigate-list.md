---
heading: For someone deploying
title: Added: goatbuilder mitigate --list, each component's mitigation switch
---

`goatbuilder mitigate --list` prints, for every component in `ops/pins/fleet-pins.yaml`, its `mitigation:` stanza (ADR 1340 decision 1): how far it is exposed, the switch that takes it off the network (with its ports or unit), and the `degrades` sentence saying what stops working while the switch is thrown. A component without a stanza says so. The verb reads only; throwing and lifting a switch on every goatnet (`goatbuilder mitigate <component>`) are designed, not built.

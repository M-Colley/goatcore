---
heading: For someone contributing
title: Added: fuzz targets for goatbuilder's readers, through a library target
---

goatbuilder has a library target, and `crates/goatbuilder/fuzz` fuzzes the release file pin reader (#2997), the fleet pin table reader (#3012) and the Ansible INI inventory readers (#3022) through it (ADR 1314, `docs/design/fuzzing-and-property-tests.md`). A teardown layer's test proves its stops ran side by side by having them meet, not by timing them (#3005).

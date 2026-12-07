---
heading: For someone deploying
title: Fixed: an inline network tap's deploy no longer fails on a correct machine
---

Network taps now run goatrope 0.4.2. On 0.4.1, an inline tap's `goatrope deploy` could check the
machine before the recorder had brought the bridge up, read the bridge down and its ports not
forwarding, and fail phase 13. 0.4.2 waits, up to 30 seconds, for the bridge to be up and every
port to forward before it checks (#2646).

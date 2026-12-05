---
heading: For someone deploying
title: "Fixed: `image rpi5`'s clone check names the boot order the way the Pi reads it"
---

Step 02's check said the boot order 0xf416 tries the SD card first. The Pi reads
it right to left and tries NVMe first, then the SD card, then USB; the check now
says so. The Pi README gives the encryption time as a measured rate and shows how
to resume an interrupted encryption so a dropped session cannot stop it.

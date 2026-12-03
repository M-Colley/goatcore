---
heading: For someone deploying
title: Fixed: Docker is running at the end of the LUKS run that follows the baseline's reboot
---

The baseline's reboot leaves a passphrase-unlocked volume locked, so Docker and containerd, which require its mount, fail at boot. The LUKS run that follows the baseline (standup phase 2, the observability host's baseline leg, join-node phase 5) reopened and mounted the volume but started neither. `luks-unlock` now starts each service named in a volume's `systemd_requires` once the volume is mounted, if it is installed and not active. A FIDO2-only volume is not opened by the play: open it with its key before that run.

---
heading: For someone deploying
title: "Fixed: GB-551 names a missing C compiler, pkg-config or PC/SC headers, not the go version"
---

`mint-site-certs.sh` builds cert-sign and ca-init when they are not on PATH; both link piv-go, which
is C code. On a machine with go and no C compiler, the build failed and GB-551 said it needed a newer
go. It now checks for a C compiler and, on Linux, pkg-config and the PC/SC headers before building,
names each one missing, and gives the packages: `sudo apt install -y build-essential pkg-config
libpcsclite-dev`. (#2687)

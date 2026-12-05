---
heading: For someone deploying
title: "Added: bundle --ubuntu carries Docker's packages from Docker's apt source, and a run installs them offline"
---

`goatbuilder bundle --ubuntu` now mirrors the packages a site's roles install from apt
sources other than Ubuntu's archive, such as docker-ce and containerd.io from Docker's.
Each source is declared in `ops/goatbuilder/apt-sources.yaml`. Its signing key is checked
against the sha256 its role pins, and the bundle's manifest names it under `apt_sources`.
A run with `--bundle` lists such a source only with that key, and refuses any other
(GB-583) before the host is changed. Offline, `docker-engine` installs Docker from the
bundle.

The package set is now the site's: a role's packages that the site switches off are
not in it. Tailscale is carried only for a site that sets `breakglass_tailscale_installed`.

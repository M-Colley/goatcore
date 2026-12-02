---
heading: For someone deploying
title: "Added: doctor --target first-bite --live reads each first-bite machine"
---

`goatbuilder doctor --target first-bite --site <site> --live` now reads each
machine of the type and says whether first-bite is installed and capturing as the
machine declares: its release is in place, `/etc/first-bite/first-bite.env`
captures on the declared `first_bite_interface`, that interface is on the machine,
the settings decode with the installed dictionary when `first_bite_dictionary` is
set, and the `first-bite` service is active and running. It changes nothing on the
machine. A fact it cannot read is reported as UNKNOWN, never as a pass. Without
`--live` the row says what `--live` would read.

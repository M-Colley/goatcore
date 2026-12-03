---
heading: For someone deploying
title: "Added: a two-driver peering's phase 13 runs the SPIRE forwards on the edge driver"
---

A peering declared `drivers: two` used to refuse every run that reached
phase 13 (GB-267). Now the controller stops at phase 13 with a hand-off
that carries, by sha256, what phase 9 rendered for the edge group, and no
SPIRE bundle file. The edge driver runs the hand-off's command, which runs
`peering-spire.yml` with `peering_spire_half=edge`: the bundle forwards on
the edge alone, writing, for each edge host, where it listens for our
SPIRE server, where each forward sends and whether each forward socket is
active; an edge host the play could not reach is named and no result is
written. It needs every carried file named
with `--expect`, reads them under its own `<work>` only, and refuses a
file in the rendered folder that was not carried (GB-278). On the
controller, `goatbuilder federate import <peering> 13 <file> --sha256
<code>` refuses a result for another peering, a forward that is not
active, a listen address that is not an IPv4 address, a result made at
another commit or from other carried files than the stop's, an import
while the checkout is no longer at the stop's commit, or a result whose
partner, inbound forward, forward targets (our SPIRE server's address,
the remote link address), outbound port, declared listen address or SPIRE
setting differs from what this controller's own Ansible reads for the edge
(GB-277, naming the key). At the stop, the controller runs the same play
with `peering_spire_half=values` and `ansible_connection=local`, which
gathers no facts, reaches no host and changes nothing, and records each
edge host's values as Ansible resolves them; a play that fails gives no
hand-off, as does a checkout that moved while it ran. Edge hosts that
read different values on either driver, an edge result naming other edge
hosts than the controller's answer, a missing value or a port that is not
a decimal number are refused at the import (GB-277, naming the host and
the key).
`goatbuilder federate <peering> --from 13` runs `peering_spire_half=core`,
the tasks on our SPIRE server host alone, told where the edge listens. It uses an imported result
only for the stop it was imported for: each new stop needs a new edge run
and import, and after the rendered files or the commit changed, once
phase 13 passed or failed, or when the imported file is gone or changed,
it makes a new hand-off and runs no play. With one driver,
`peering_spire_half` defaults to `both` and phase 13 runs as before.

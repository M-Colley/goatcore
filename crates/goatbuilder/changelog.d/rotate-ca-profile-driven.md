---
heading: For someone deploying
title: "Changed: rotate <partner> ca retire and gap wait until the goat profile derives the new CA"
---

Our package carries the CA the goat profile derives, so `goatbuilder federate
rotate <partner> ca retire` and `rotate <partner> ca gap` are refused (GB-318)
until the profile's root bundle and certificate derive the CA the stage moves
to: rotate the site's CA first. The refusal names the CA the profile derives
now, or why none could be derived.

---
heading: For someone deploying
title: "Fixed: a joining site's standup takes the founder's NetBird token"
---

A joining site's standup no longer asks for a first login on its own dashboard and a
new NetBird token at phase 11. NetBird's users and tokens replicate from the founder,
so a joining site takes the founder's bootstrap token, `<FOUNDER>_NB_API_TOKEN`. When
that token is available, phase 11 has nothing to do. When it is not, the run stops at
phase 11 and names it. Each phase of the joining site's run reads the founder's value
under the site's own name, `<SITE>_NB_API_TOKEN`, in that phase's environment only;
nothing is stored under the joining site's name. `goatbuilder standup` and
`goat-standup.sh` plan it the same way, on either profile.

---
heading: For someone deploying
title: "Fixed: an empty first-login password variable is refused with its code, GB-535"
---

When `join-node`'s phase 2 has to seed the SSH key with the node's first-login
password and the variable that holds it is empty or unset, the refusal now
starts with `GB-535:` and names the variable, so a drill log or a terminal
names the error. Nothing is sent to the node, as before, and the exit is still 65.

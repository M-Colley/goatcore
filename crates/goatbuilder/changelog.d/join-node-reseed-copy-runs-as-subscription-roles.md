---
heading: For someone deploying
title: Fixed: join-node --reseed copies its tables as the subscription's roles and resumes after a stop
---

The table copy of `join-node --reseed` runs as the roles of the subscription's connection strings. The reseed step now gives each a role, for the length of the copy, holding exactly what the copy needs, and the synced step drops it. Before it truncates anything, the step refuses a copied table the copy cannot run under, a trigger or row-level security, naming each (GB-485). A run that stops after its truncate resumes the copy, including what the founder changed while it was stopped; a table it recorded that is no longer there is named (GB-488). (#1898)

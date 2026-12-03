---
heading: For someone deploying
title: Fixed: join-node --reseed from the hub keeps the hub's platform admins
---

In a database with the platform-admin guard, the table copy of `join-node --reseed` from the hub now keeps the identities holding `PLATFORM-ADMIN` as the hub has them; from a founder that is not the hub the group is stripped and logged, as before. The synced step refuses while the rebuilt site holds a platform admin the hub does not, naming each (GB-349), and the reseed step refuses a founder subscription name too long for the guard to tell the copy apart (GB-489). (#1899)

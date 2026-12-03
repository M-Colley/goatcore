---
heading: For someone deploying
title: Changed: join-node --reseed's first step deletes and names copy markers a stopped run left
---

In a database with the platform-admin guard, the first step of `join-node --reseed` (`lost`) now deletes each copy marker (`goat_reseed_copy`) a stopped run left and prints a line naming it, its role and when it was written. The one marker it keeps is that of the subscription from the founder the rebuild copies through, in a database it rebuilds, while that copy is under way; it prints a line saying so, and the rebuild's synced step deletes it. The reseed step's own sweep keeps the same marker and deletes every other. (#1905)

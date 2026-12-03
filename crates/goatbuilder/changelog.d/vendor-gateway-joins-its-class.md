---
heading: For someone deploying
title: "Changed: join-node adds a vendor gateway to VENDOR-GATEWAY"
---

`join-node --class vendor-gateway` was refused at phase 10 (GB-430). Its type
file now declares its own node class (ADR 1275 2f), so phase 10 mints the
machine's key with `VENDOR-GATEWAY` alone. The class is not delegable, only the
vendor-gateway type may declare it, and an overlay's type never does. The run is
refused before the machine changes (GB-431) unless the site's taxonomy has the
class and a rule of its rule intents lets PLATFORM-ADMIN reach it on SSH. The
public `zagros` taxonomy lists the class with no rules, so a site supplies the
rules in its own intents.

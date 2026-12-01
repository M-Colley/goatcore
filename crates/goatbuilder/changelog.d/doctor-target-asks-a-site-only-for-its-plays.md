---
heading: For someone deploying
title: Fixed: doctor --target asks a joining site only for the plays it runs
---
`goatbuilder doctor --target obs --site <site>` refused a joining site because `utility-host-bootstrap.yml` was not in the tree. That play belongs to the obs utility leg, which runs only at the founder: `join-node` skips it at a joining site. doctor now checks only the plays of the steps that apply to the site, as join-node picks them. At a joining site, the plays row says so.

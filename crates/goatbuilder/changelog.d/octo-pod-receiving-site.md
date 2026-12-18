---
heading: For someone deploying
title: Changed: an octo-pod's group declares the site that receives the pod's data
---

`ops/ansible/octo-pod-deploy.yml` sets the pod's receiving site before `octo-pod apply`, on a new pod and on one that has an identity, where the octo-pod release has `set-site`. A release without it installs as before. Declare the site in the group_vars of the pod's group as `octo_pod_receiving_site`; unset, it is the group's `site_id`. With neither, the play stops before it installs anything (GB-653). (#3927)

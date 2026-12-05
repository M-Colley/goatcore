---
heading: For someone deploying
title: "Added: goatbuilder bundle reads a host-wide image cache before any registry (GOATBUILDER_IMAGE_CACHE)"
---

Set `GOATBUILDER_IMAGE_CACHE` to a directory, an OCI image layout, and `goatbuilder bundle`
copies each pinned image whose digest the cache already holds from it, with no request
to the registry. A request by digest still counts against a registry's pull limit, such
as Docker Hub's. Only the images the cache lacks are pulled, and they are added to it
for the next bundle on the host. A cached file is used only when its bytes have the
digest that names it. Unset, every image is pulled as before.

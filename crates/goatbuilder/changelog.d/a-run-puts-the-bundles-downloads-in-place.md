---
heading: For someone deploying
title: "Added: standup --bundle puts the bundle's downloads where the roles look for them"
---

A run with `--bundle` copies each download the bundle holds (`bin/<hex>`, an item of
kind `binary` in its manifest) to the path the role that needs it downloads to, before the first
package. It copies only the downloads this checkout declares, with the same path,
checksum and file name; a bundle naming any other file is refused before anything is copied (GB-570,
GB-571). The roles check the same checksum and fetch nothing that is already in place.
The goat-get and goat-docs downloads no longer force a fresh download when the file
in place has the declared checksum.

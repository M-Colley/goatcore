#!/bin/sh
# graceful-patch.sh <dir>: run in a Kratos or Hydra source tree by
# ops/ory-fips/Dockerfile. Copies the github.com/ory/graceful module the tree
# requires to <dir>, adds a call to AfterDefaults before WithDefaults returns
# and the file graceful_after_defaults.go, and points the tree at the copy
# (go mod edit -replace). The binary's build information names the
# replacement. Stops when WithDefaults no longer has the one `return srv` this
# patches, so a changed graceful fails the build.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
out="$1"
go mod download github.com/ory/graceful
ver="$(go list -m -f '{{.Version}}' github.com/ory/graceful)"
dir="$(go list -m -f '{{.Dir}}' github.com/ory/graceful)"
rm -rf "$out"
cp -R "$dir" "$out"
chmod -R u+w "$out"
src="$out/http_defaults.go"
grep -q '^func WithDefaults(srv \*http.Server) \*http.Server {$' "$src" \
  || { echo "graceful-patch: graceful $ver has no WithDefaults(srv *http.Server)" >&2; exit 1; }
[ "$(grep -c '^	return srv$' "$src")" = 1 ] \
  || { echo "graceful-patch: graceful $ver http_defaults.go does not have exactly one 'return srv'" >&2; exit 1; }
awk '/^\treturn srv$/ { print "\tif AfterDefaults != nil {"; print "\t\tAfterDefaults(srv)"; print "\t}" } { print }' \
  "$dir/http_defaults.go" > "$src"
cp "$here/graceful_after_defaults.go" "$out/goat_after_defaults.go"
go mod edit -replace "github.com/ory/graceful=$out"
echo "graceful-patch: github.com/ory/graceful $ver patched in $out"

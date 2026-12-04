#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# bundle-apt.sh OUT — the site bundle's package mirror (docs/design/site-bundle.md
# sections 2 and 4). `goatbuilder bundle --ubuntu <release>` runs it inside a
# clean container of that Ubuntu release and the site's architecture, with the
# bundle directory mounted at OUT, and OUT/packages.txt naming the package set
# (ops/scripts/bundle-packages.py), one per line.
#
# apt reads the release's indexes, checking each InRelease against the archive
# key the image ships, and downloads every package of the set with all of its
# dependencies, against an empty dpkg status so nothing is left out because the
# container happens to have it. apt checks each file against the indexes. It
# writes:
#
#   OUT/apt/dists/<suite>/InRelease and .../Packages.xz   as the archive published them
#   OUT/apt/pool/...                                   each package at its pool path
#   OUT/apt/packages.tsv     name, version, arch, sha256, pool path, one per file
#   OUT/apt/not-in-archive.txt   each package of the set the release does not carry
#
# The release's base system (every package installed in its image) is mirrored
# with the set, at the archive's versions, so a host can upgrade what the set's
# newer libraries need.
#
# A package the release does not carry (one from a third-party apt source) is
# listed, not fetched; the rest are still mirrored. What it writes is left
# owned by the owner of OUT.
set -euo pipefail

out="${1:?usage: bundle-apt.sh OUT (OUT/packages.txt names the packages)}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chmod 755 "$work"
: > "$work/status"
mkdir -p "$work/archives/partial" "$out/apt"
if id _apt >/dev/null 2>&1; then chown _apt "$work/archives/partial"; fi
opts=(-o Acquire::GzipIndexes=false -o Dir::State::status="$work/status" -o Dir::Cache::archives="$work/archives" -o APT::Install-Recommends=false)

export DEBIAN_FRONTEND=noninteractive
apt-get "${opts[@]}" update -qq

found=()
: > "$out/apt/not-in-archive.txt"
while IFS= read -r p; do
    [ -n "$p" ] || continue
    if [ -n "$(apt-cache "${opts[@]}" madison "$p" 2>/dev/null)" ]; then
        found+=("$p")
    else
        printf '%s\n' "$p" >> "$out/apt/not-in-archive.txt"
    fi
done < "$out/packages.txt"

# The release's base system, every package installed in its image, joins the
# set at the archive's versions. A host already has these, at older versions,
# and nothing declares them: a package whose libraries are newer than the
# host's needs its Essential packages (util-linux, bsdutils) upgraded to match,
# and a mirror without them cannot install it.
while IFS= read -r p; do
    found+=("$p")
done < <(dpkg-query -W -f '${Package}\n')

: > "$out/apt/packages.tsv"
if [ "${#found[@]}" -gt 0 ]; then
    apt-get "${opts[@]}" install --download-only --print-uris -y -qq "${found[@]}" | grep "^'" > "$work/uris"
    apt-get "${opts[@]}" install --download-only -y -qq "${found[@]}" >/dev/null
    # Each line: 'URI' FILE SIZE HASH. The pool path is the URI from /pool/ on,
    # with apt's escapes undone, as the Packages index's Filename names it.
    while read -r uri file _rest; do
        uri="${uri//\'/}"
        rel="pool/${uri#*/pool/}"
        rel=$(printf '%s' "$rel" | sed -e 's/%7[eE]/~/g' -e 's/%2[bB]/+/g' -e 's/%3[aA]/:/g' -e 's/%25/%/g')
        mkdir -p "$out/apt/$(dirname "$rel")"
        cp "$work/archives/$file" "$out/apt/$rel"
        sum=$(sha256sum "$out/apt/$rel" | cut -d' ' -f1)
        printf '%s\t%s\t%s\t%s\t%s\n' \
            "$(dpkg-deb -f "$out/apt/$rel" Package)" "$(dpkg-deb -f "$out/apt/$rel" Version)" \
            "$(dpkg-deb -f "$out/apt/$rel" Architecture)" "$sum" "$rel" >> "$out/apt/packages.tsv"
    done < "$work/uris"
fi

# The indexes: each suite's InRelease as apt fetched and checked it, and each
# Packages index the sources name as the archive's own Packages.xz, checked
# against the sha256 that InRelease gives it.
for f in /var/lib/apt/lists/*_dists_*_InRelease; do
    [ -f "$f" ] || continue
    rel="dists/$(basename "$f" | sed 's/^.*_dists_//' | tr '_' '/')"
    mkdir -p "$out/apt/$(dirname "$rel")"
    cp "$f" "$out/apt/$rel"
done
# shellcheck disable=SC2016 # $(URI) is apt's own format field, not a shell expansion
apt-get "${opts[@]}" indextargets --format '$(URI)' 'Created-By: Packages' | while read -r uri; do
    rel="dists/${uri#*/dists/}"
    suite="${rel#dists/}"
    suite="${suite%%/*}"
    inner="${rel#dists/"$suite"/}.xz"
    sum=$(awk -v f="$inner" '/^SHA256:/ {s = 1; next} /^[^ ]/ {s = 0} s && $3 == f {print $1}' "$out/apt/dists/$suite/InRelease")
    [ -n "$sum" ] || { echo "bundle-apt: $suite's InRelease names no $inner" >&2; exit 1; }
    mkdir -p "$out/apt/$(dirname "$rel")"
    /usr/lib/apt/apt-helper download-file "$uri.xz" "$work/archives/partial/index.xz" "SHA256:$sum" >/dev/null
    mv "$work/archives/partial/index.xz" "$out/apt/$rel.xz"
done

# The container runs as root; what it wrote belongs to whoever owns OUT, so the
# person who built the bundle can move or remove it.
chown -R "$(stat -c %u:%g "$out")" "$out/apt"

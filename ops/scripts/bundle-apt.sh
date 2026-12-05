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
#   OUT/apt/dists/<suite>/<component>/{i18n/Translation-en,cnf/Commands-<arch>,dep11/Components-<arch>.yml}.xz   where InRelease names them
#   OUT/apt/pool/...                                   each package at its pool path
#   OUT/apt/packages.tsv     name, version, arch, sha256, pool path, one per file
#   OUT/apt/not-in-archive.txt   each package of the set the release does not carry
#
# The release's base system (every package installed in its image) is mirrored
# with the set, at the archive's versions, so a host can upgrade what the set's
# newer libraries need.
#
# With OUT/apt-sources.tsv (name, uri, suite, components, key URL, key sha256,
# tab-separated; ops/scripts/bundle-packages.py --sources), each other apt source
# a role installs from is read too: its signing key is downloaded and checked
# against the sha256 the role pins (a key with other bytes stops the build
# before anything is written), and apt checks the source's InRelease against
# it. Its files go under OUT/apt/sources/<name>/ as that source published them
# (dists/, and each package at the Filename its index gives), with the key at
# OUT/apt/sources/<name>/key.asc or key.gpg. {codename} in a suite or key URL is
# the release's.
#
# A package no source carries is listed, not fetched; the rest are still
# mirrored. What it writes is left owned by the owner of OUT, also when it stops.
set -euo pipefail

out="${1:?usage: bundle-apt.sh OUT (OUT/packages.txt names the packages)}"
work=$(mktemp -d)
# The container runs as root; whatever it wrote, finished or not, belongs to whoever
# owns OUT, so the person who built the bundle can move or remove it.
trap 'rm -rf "$work"; if [ -d "$out/apt" ]; then chown -R "$(stat -c %u:%g "$out")" "$out/apt"; fi' EXIT
chmod 755 "$work"
: > "$work/status"
mkdir -p "$work/archives/partial" "$out/apt"
if id _apt >/dev/null 2>&1; then chown _apt "$work/archives/partial"; fi
opts=(-o Acquire::GzipIndexes=false -o Dir::State::status="$work/status" -o Dir::Cache::archives="$work/archives" -o APT::Install-Recommends=false)

export DEBIAN_FRONTEND=noninteractive
# The image's own packages, before anything is installed in it (below).
dpkg-query -W -f '${Package}\n' > "$work/base"
# shellcheck source=/dev/null
codename=$(. /etc/os-release && printf '%s' "$VERSION_CODENAME")

# Each other source: name|uri|key extension, for placing what apt fetches from it.
srcs=()
if [ -s "$out/apt-sources.tsv" ]; then
    # The sources are https: the image needs the CA bundle to reach them.
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null
    mkdir -p "$work/keys"
    while IFS=$'\t' read -r name uri suite comps key_url key_sha; do
        [ -n "$name" ] || continue
        suite="${suite//\{codename\}/$codename}"
        key_url="${key_url//\{codename\}/$codename}"
        if ! /usr/lib/apt/apt-helper download-file "$key_url" "$work/archives/partial/key" "SHA256:$key_sha" >/dev/null 2>&1; then
            echo "bundle-apt: apt source $name: the key at $key_url is not the one its role pins (sha256 $key_sha), or could not be fetched" >&2
            exit 1
        fi
        ext=gpg
        if head -c 5 "$work/archives/partial/key" | grep -q -- '-----'; then ext=asc; fi
        mv "$work/archives/partial/key" "$work/keys/$name.$ext"
        chmod 644 "$work/keys/$name.$ext"
        printf 'Types: deb\nURIs: %s\nSuites: %s\nComponents: %s\nSigned-By: %s\n' "$uri" "$suite" "$comps" "$work/keys/$name.$ext" > "/etc/apt/sources.list.d/goat-bundle-$name.sources"
        srcs+=("$name|$uri|$ext")
    done < "$out/apt-sources.tsv"
fi

# The directory under OUT/apt/ for what apt fetched from a URI: sources/<name>/
# for another source's, with the part of the URI after that source's.
root_of() {
    local s
    for s in "${srcs[@]}"; do
        IFS='|' read -r n u _ <<< "$s"
        case "$1" in "$u"/*) printf 'sources/%s/%s\n' "$n" "${1#"$u"/}"; return ;; esac
    done
    printf '\n'
}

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
done < "$work/base"

: > "$out/apt/packages.tsv"
if [ "${#found[@]}" -gt 0 ]; then
    apt-get "${opts[@]}" install --download-only --print-uris -y -qq "${found[@]}" | grep "^'" > "$work/uris"
    apt-get "${opts[@]}" install --download-only -y -qq "${found[@]}" >/dev/null
    # Each line: 'URI' FILE SIZE HASH. The pool path is the URI from /pool/ on,
    # with apt's escapes undone, as the Packages index's Filename names it.
    while read -r uri file _rest; do
        uri="${uri//\'/}"
        rel=$(root_of "$uri")
        [ -n "$rel" ] || rel="pool/${uri#*/pool/}"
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
    base=""
    for s in "${srcs[@]}"; do
        IFS='|' read -r n u _ <<< "$s"
        prefix=$(printf '%s' "${u#*://}" | tr '/' '_')
        case "$(basename "$f")" in "$prefix"_dists_*) base="sources/$n/" ;; esac
    done
    rel="${base}dists/$(basename "$f" | sed 's/^.*_dists_//' | tr '_' '/')"
    mkdir -p "$out/apt/$(dirname "$rel")"
    cp "$f" "$out/apt/$rel"
done
# One index of a suite, kept as InRelease names it, checked against the sha256 it gives:
# keep_index <base> <suite> <rel> <uri> <required>, with rel and uri naming the index
# without its compression suffix. Ubuntu's archive publishes .xz; another source may
# publish only .gz or the plain file, so the first of those InRelease names is the one
# kept. An index InRelease does not name is an error when required, and skipped when not.
keep_index() {
    local base="$1" suite="$2" rel="$3" uri="$4" required="$5" sum="" ext inner from
    for ext in .xz .gz ""; do
        inner="${rel#dists/"$suite"/}$ext"
        sum=$(awk -v f="$inner" '/^SHA256:/ {s = 1; next} /^[^ ]/ {s = 0} s && $3 == f {print $1}' "$out/apt/${base}dists/$suite/InRelease")
        [ -z "$sum" ] || break
    done
    if [ -z "$sum" ]; then
        [ "$required" = yes ] || return 0
        echo "bundle-apt: ${base}$suite's InRelease names no ${rel#dists/"$suite"/}" >&2; exit 1
    fi
    mkdir -p "$out/apt/${base}$(dirname "$rel")"
    # Where InRelease says Acquire-By-Hash, the index is fetched by its sha256, as apt
    # fetches it: that path never changes, while the plain one can hold another copy
    # on a mirror the archive is still syncing.
    from="$uri$ext"
    if grep -q '^Acquire-By-Hash: *yes' "$out/apt/${base}dists/$suite/InRelease"; then
        from="${uri%/*}/by-hash/SHA256/$sum"
    fi
    /usr/lib/apt/apt-helper download-file "$from" "$work/archives/partial/index" "SHA256:$sum" >/dev/null
    mv "$work/archives/partial/index" "$out/apt/${base}$rel$ext"
}
# Each Packages index the sources name, and beside it the component's
# i18n/Translation-en, cnf/Commands-<arch> and dep11/Components-<arch>.yml where
# InRelease names them: a server's apt reads Translation-en (Ubuntu's container image
# alone turns languages off), and Ubuntu's server image has command-not-found and
# appstream, whose apt configuration reads the other two. apt-get update fails when
# the mirror lacks an index it reads that InRelease names.
# shellcheck disable=SC2016 # $(URI) is apt's own format field, not a shell expansion
apt-get "${opts[@]}" indextargets --format '$(URI)' 'Created-By: Packages' | while read -r uri; do
    base=$(root_of "$uri")
    base="${base%%dists/*}"
    rel="dists/${uri#*/dists/}"
    suite="${rel#dists/}"
    suite="${suite%%/*}"
    keep_index "$base" "$suite" "$rel" "$uri" yes
    case "$rel" in
        */binary-*/Packages)
            arch="${rel%/Packages}"; arch="${arch##*/binary-}"
            for extra in i18n/Translation-en "cnf/Commands-$arch" "dep11/Components-$arch.yml"; do
                keep_index "$base" "$suite" "${rel%/binary-*}/$extra" "${uri%/binary-*}/$extra" no
            done
            ;;
    esac
done

# Each other source's key, beside its indexes: the run checks it against the
# role's pin again before apt reads the source.
for s in "${srcs[@]}"; do
    IFS='|' read -r n _ ext <<< "$s"
    mkdir -p "$out/apt/sources/$n"
    cp "$work/keys/$n.$ext" "$out/apt/sources/$n/key.$ext"
done


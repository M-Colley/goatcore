#!/usr/bin/env bash
# GNU's immutable source archive, built serially for its old dependency graph.
set -euo pipefail
if [ "$#" -ne 1 ]; then
  echo "usage: build-bash32.sh <install-prefix>" >&2
  exit 2
fi
prefix=$1
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
# Each source in turn, each retried with a short bound; the digest below decides
# whatever serves it.
fetched=
for url in \
  https://ftpmirror.gnu.org/bash/bash-3.2.57.tar.gz \
  https://mirrors.kernel.org/gnu/bash/bash-3.2.57.tar.gz \
  https://ftp.gnu.org/gnu/bash/bash-3.2.57.tar.gz; do
  if curl -fsSL --retry 2 --connect-timeout 10 --max-time 60 "$url" -o "$scratch/bash.tar.gz"; then
    fetched=$url
    break
  fi
  echo "bash 3.2.57: $url did not serve the archive" >&2
done
if [ -z "$fetched" ]; then
  echo "FAIL: no source served GNU Bash 3.2.57" >&2
  exit 1
fi
digest=3fa9daf85ebf35068f090ce51283ddeeb3c75eb5bc70b1a4a7cb05868bfe06a4
actual=$(shasum -a 256 "$scratch/bash.tar.gz")
if [ "${actual%% *}" != "$digest" ]; then
  echo "FAIL: GNU Bash 3.2.57 archive checksum mismatch" >&2
  exit 1
fi
tar -xzf "$scratch/bash.tar.gz" -C "$scratch"
cd "$scratch/bash-3.2.57"
# Both flags are needed: build tools do not inherit CFLAGS in Bash 3.2.
CFLAGS='-O2 -std=gnu89 -Wno-implicit-function-declaration' \
CFLAGS_FOR_BUILD='-O2 -std=gnu89 -Wno-implicit-function-declaration' \
  ./configure --prefix="$prefix"
make
make install
# Expand version fields in the newly built interpreter, not this shell.
# shellcheck disable=SC2016
"$prefix/bin/bash" -c 'test "${BASH_VERSINFO[0]}:${BASH_VERSINFO[1]}:${BASH_VERSINFO[2]}" = "3:2:57"'

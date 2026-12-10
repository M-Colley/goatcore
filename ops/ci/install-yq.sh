#!/usr/bin/env bash
# Install mikefarah's yq from its GitHub release into a directory, refusing a
# binary whose SHA-256 is not pinned here; the caller puts the directory on
# PATH. GitHub's ubuntu-24.04 image ships a yq; a self-hosted runner's image
# may not, and scripts the tests run (create-assay-probe-identity.sh,
# mint-site-certs.sh) refuse without one.
#   bash ops/ci/install-yq.sh <dir>
set -euo pipefail
dir="${1:?usage: install-yq.sh <dir>}"
version=v4.44.3
case "$(uname -m)" in
  x86_64)  arch=amd64; sha256=a2c097180dd884a8d50c956ee16a9cec070f30a7947cf4ebf87d5f36213e9ed7 ;;
  aarch64) arch=arm64; sha256=0e7e1524f68d91b3ff9b089872d185940ab0fa020a5a9052046ef10547023156 ;;
  *) echo "install-yq: no pinned yq for $(uname -m)" >&2; exit 1 ;;
esac
mkdir -p "$dir"
curl -fsSL --retry 3 -o "$dir/yq.download" \
  "https://github.com/mikefarah/yq/releases/download/${version}/yq_linux_${arch}"
echo "${sha256}  $dir/yq.download" | sha256sum -c -
mv "$dir/yq.download" "$dir/yq"
chmod +x "$dir/yq"
"$dir/yq" --version

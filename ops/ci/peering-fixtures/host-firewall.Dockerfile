# The image of ops/ci/test-host-firewall-role.sh, the systemd hosts the firewall role reaches over SSH.
# Published from main by .github/workflows/peering-fixtures.yml; CI pulls it by the digest in
# pin.txt while this file is as pinned, and builds it from here otherwise (ops/ci/peering-fixtures.sh).
# The base is pinned by digest, to the ubuntu:24.04 release the CI apt cache holds packages
# for: a newer base builds only while Ubuntu's mirror answers (docs/design/ci-apt-failover.md).
FROM ubuntu:noble-20261024.1@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852
ARG UBUNTU_MIRROR=
# CI passes the runner's Ubuntu mirror (.github/actions/apt-failover); unset, the image's sources stay.
RUN if [ -n "$UBUNTU_MIRROR" ] && [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
      sed -i -E "s#https?://(archive|security)\.ubuntu\.com/ubuntu/?#$UBUNTU_MIRROR/#" /etc/apt/sources.list.d/ubuntu.sources; fi
# Retry transient mirror failures, but never build from a partial index refresh.
RUN printf '%s\n' 'Acquire::Retries "3";' 'Acquire::http::Timeout "20";' 'Acquire::https::Timeout "20";' > /etc/apt/apt.conf.d/80-ci-network
RUN apt-get update -o APT::Update::Error-Mode=any && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      systemd systemd-sysv sudo openssh-server openssh-client python3 python3-pip python3-yaml \
      nftables iproute2 iputils-ping sshpass \
 && pip3 install --break-system-packages -q 'ansible-core>=2.16,<2.21' \
 && useradd -m -s /bin/bash ops && echo 'ops ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/ops \
 && echo 'ops:fixture-password-only' | chpasswd \
 && systemctl enable ssh
CMD ["/sbin/init"]

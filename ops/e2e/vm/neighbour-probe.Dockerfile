# The compromised-neighbour probe's image (docs/design/compromised-neighbour-probe.md §2):
# probe.py and a Python to run it, nothing else. Built on the CI runner with
# ops/e2e/neighbour-probe as its context (goatlite-vm-image.yml, job neighbour-probe) and
# loaded onto the goatlite under test by ops/e2e/neighbour-probe/run-founder.sh. It sits in
# ops/e2e/vm/, whose pinned bases Dependabot already refreshes (.github/dependabot.yml).
# The base is pinned by digest, the ubuntu:24.04 release the CI apt cache holds packages for.
FROM ubuntu:noble-20261024.1@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852
ARG UBUNTU_MIRROR=
# CI passes the runner's Ubuntu mirror (.github/actions/apt-failover); unset, the image's sources stay.
RUN if [ -n "$UBUNTU_MIRROR" ] && [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
      sed -i -E "s#https?://(archive|security)\.ubuntu\.com/ubuntu/?#$UBUNTU_MIRROR/#" /etc/apt/sources.list.d/ubuntu.sources; fi
# Retry transient mirror failures, but never build from a partial index refresh.
RUN printf '%s\n' 'Acquire::Retries "3";' 'Acquire::http::Timeout "20";' 'Acquire::https::Timeout "20";' > /etc/apt/apt.conf.d/80-ci-network
RUN apt-get update -o APT::Update::Error-Mode=any && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3-minimal && rm -rf /var/lib/apt/lists/*
COPY probe.py /probe/probe.py
# Docker's default user and capabilities: what a compromised service image would have.
ENTRYPOINT ["python3", "/probe/probe.py"]

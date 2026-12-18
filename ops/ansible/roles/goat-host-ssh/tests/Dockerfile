# The caller supplies a pinned Ubuntu image from ops/goatbuilder/bundle-ubuntu.yaml.
ARG BASE
FROM ${BASE}
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    openssh-server openssh-client python3 netcat-openbsd sudo && \
    mkdir -p /run/sshd && useradd --create-home testadmin && \
    rm -f /etc/ssh/ssh_host_*key* /var/lib/apt/lists/*Packages*

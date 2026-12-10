# shellcheck shell=bash
# herd-stub.sh: goatstuff's herd console stub on a network-jump machine (ADR 1299
# decision 5), for the jump box's VM type (types/network-jump.sh) and founder.sh's
# network-jump leg. Each function prints a script for `sudo sh -eu` on the machine;
# the caller sends it over its own SSH. The stub stands in for the herd console and
# an SSH device, on the connector's own container network, so nothing listens on
# the machine.

# herd_stub_material <stub image> <console SPIFFE ID> <connector SPIFFE ID> <stub name>:
# the stub writes a test CA, the console's and the connector's SVIDs, the device's
# host key and known_hosts line and the connector's SSH key; the connector's are put
# where the role reads them (goatstuff's herd-connector defaults), readable by the
# image's user, 65532, only.
herd_stub_material() {
  cat <<SH
mkdir -p /var/lib/herd-console-stub /run/spiffe /etc/herd-connector
chown 65532:65532 /var/lib/herd-console-stub
docker run --rm -v /var/lib/herd-console-stub:/m "$1" gen -dir /m \
  -console-id $2 -connector-id $3 -target $4:2222
cd /var/lib/herd-console-stub
install -o 65532 -g 65532 -m 0644 cert.pem /run/spiffe/cert.pem
install -o 65532 -g 65532 -m 0600 key.pem /run/spiffe/key.pem
install -o 65532 -g 65532 -m 0644 bundle.pem /run/spiffe/spire-bundle.pem
install -o 65532 -g 65532 -m 0600 ssh_key /etc/herd-connector/ssh_key
install -o 65532 -g 65532 -m 0644 known_hosts /etc/herd-connector/known_hosts
SH
}

# herd_stub_run <stub image> <connector SPIFFE ID> <stub name>: the stub on the
# connector's container network serves the console and the device, waits for the
# connector's hello, and checks a shell round trip, a session the device closes and
# an unsupported mode refused. It prints PASS or FAIL per check and exits 1 on a FAIL.
herd_stub_run() {
  cat <<SH
net=\$(docker inspect -f '{{range \$k, \$v := .NetworkSettings.Networks}}{{\$k}}{{end}}' herd-connector)
docker run --rm --name $3 --network "\$net" -v /var/lib/herd-console-stub:/m:ro "$1" run -dir /m \
  -connector-id $2 -listen :8443 -target-listen :2222 -target $3:2222 -timeout 2m
SH
}

# herd_stub_other_host_key <stub name>: known_hosts declares another key for the
# device, and the connector is restarted to read it.
herd_stub_other_host_key() {
  cat <<SH
rm -f /tmp/other-host-key /tmp/other-host-key.pub
ssh-keygen -q -t ed25519 -N '' -f /tmp/other-host-key
printf '[$1]:2222 %s\n' "\$(cut -d' ' -f1,2 /tmp/other-host-key.pub)" > /etc/herd-connector/known_hosts
docker restart herd-connector >/dev/null
SH
}

# herd_stub_declared_host_key: the device's own key back in known_hosts, and the
# connector restarted to read it.
herd_stub_declared_host_key() {
  cat <<SH
install -o 65532 -g 65532 -m 0644 /var/lib/herd-console-stub/known_hosts /etc/herd-connector/known_hosts
docker restart herd-connector >/dev/null
SH
}

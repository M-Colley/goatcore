# goat-zenoh-edge

One dedicated Zenoh router per federated partner, on the peering edge host
(ADR 1157). The play is `ops/ansible/peering-zenoh-edge.yml`, phase 12 of
`goatbuilder federate` and `ops/scripts/peering-standup.sh`. Every variable,
with the reason for it, is in [defaults/main.yml](defaults/main.yml). Design:
[cross-sovereign-federation.md](../../../../docs/design/cross-sovereign-federation.md).

The role takes its values from two places. `goat federate apply` renders the
agreement half (partner id and name, key expressions, transport addresses) into
`<fed_work>/applied/ops/ansible/group_vars/<edge group>/`. The deployment half
(image, our CA, core endpoints, trust mode) goes in the deployment's own
group_vars. The role refuses to run with any required value empty.

## Peering certificates

The edge reads five files: two leaves with their keys, which phase 8
(`ops/federation/standup/mint-peering-leaves.sh`) mints into `<fed_work>/pki/`,
and the partner's CA, which phase 5 places at `<fed_work>/theirs-ca.pem`.

With `goat_zenoh_edge_install_certs: true` the role installs them itself, from
the run's working directory on the controller, into the per-peering directory
`goat_zenoh_edge_cert_dir`, and our CA's certificate too, as `<cert_dir>/our-ca.pem`
from `<fed_work>/pki/our-ca.pem` (never the CA's key: a source holding a private key
is refused). A driver that is not the edge host needs this: `goatbuilder federate`
refuses phase 12 (GB-275) when the edge mounts files from the driver's `<work>/pki`
and nothing installs them. With it false (the default for now), a person places
the files on the edge and sets the five path variables to them.

| Variable | Default | What |
|---|---|---|
| `goat_zenoh_edge_install_certs` | `false` | install the five files from the run's working directory |
| `goat_zenoh_edge_keys_on_edge` | `false` | a two-driver peering (`drivers: two`): install the certificates beside the two keys the edge made in phase 2, and copy no key (below) |
| `goat_zenoh_edge_cert_dir` | `/etc/goat-zenoh-edge-<partner>/tls` | the per-peering directory on the edge. `goatbuilder federate allocate` renders this same value for a group with the switch on; it is never the allocated `cert_dir`, which is `<work>/pki`, the source on the controller (`goat_zenoh_edge_cert_src_dir`) |
| `goat_zenoh_edge_cert_src_dir` | `<fed_work>/pki` | the leaves, on the controller |
| `goat_zenoh_edge_partner_ca_src` | `<fed_work>/theirs-ca.pem` | the partner's CA, on the controller |
| `goat_zenoh_edge_agreement_src` | `<fed_work>/agreement.json` | the agreement that names both CA fingerprints |
| `goat_zenoh_edge_partner_ca_fingerprint` | empty (read from the agreement) | a pin; a value that differs from the agreement is refused |
| `goat_zenoh_edge_cert_min_valid_seconds` | `0` | refuse a leaf or the partner CA with less remaining lifetime (0 refuses only an expired one) |
| `goat_zenoh_edge_cert_owner`, `_group` | `root` | owner of the installed files |

The driver passes `-e fed_work=<work>`, as it does for every peering play. When
installing, the five path variables (`goat_zenoh_edge_outward_cert`, `_key`,
`goat_zenoh_edge_inward_cert`, `_key`, `goat_zenoh_edge_partner_ca_path`) are
derived from `goat_zenoh_edge_cert_dir`; a deployment that still sets one of them
to another path is refused with the name of the setting to remove.

With `goat_zenoh_edge_keys_on_edge: true` as well (a peering declared
`drivers: two`), the edge made its own two keys in phase 2 (`tasks/edge-keys.yml`)
and phase 8 signed their requests, so the driver's `<fed_work>/pki/` holds the two
certificates and no key. The role reads no key on the driver and copies none. A
key file beside the certificates there is refused. The directory must carry this
peering's `.peering` marker, checked before any key. On the edge, each key must be
a regular file of mode 0600 owned by `goat_zenoh_edge_cert_owner`, with no second
hard link, readable by openssl without a passphrase, the key of the certificate
phase 8 signed, and named by its `.edge-made-<leaf>` marker. Each certificate is
installed once: an installed leaf, partner CA or our CA (when the role installs
it) whose bytes differ from the one checked (a CA file as the role writes it, in
standard form) is refused (GB-267), and the same files again change nothing. Every refusal comes before the first write.

Before the role writes anything on the edge, `tasks/certificates-check.yml`
runs `files/check-peering-certs.py` on the controller, and the role stops on any
failure. The script reads each file once (no symlink, regular files only) into a
private temporary directory and checks those copies:

- the agreement (`<fed_work>/agreement.json`, trusted as phase 6 verified it)
  names exactly two distinct parties, one of them the partner; a malformed one
  is a refusal, not a traceback;
- each leaf file holds exactly one certificate; each key belongs to its
  certificate (public keys compared) and has mode 0600;
- each leaf carries the identity the agreement derives, as phase 8 mints it:
  outward subject `CN=fed.<us>.<them>.01`, inward `CN=fed.<them>.<us>.01`, the
  same DNS SAN, `CA:FALSE`, and is neither CA certificate itself;
- a CA file holds only CERTIFICATE blocks in the standard form, and the edge's
  CA files are written from the certificates the check read, in standard form;
- our CA file, `goat_zenoh_edge_our_ca_path` (read from
  `goat_zenoh_edge_our_ca_src` on the controller when the role installs it, else
  from the edge), holds a certificate for each CA the agreement names for us: our
  `ca_fingerprint` and, on an agreement v2, our `ca_fingerprint_next` (ADR 1242).
  It holds exactly those, each once, whether the role installs it or it is
  placed by hand: a hand-placed bundle that adds a root or other issuer is
  refused, naming the file (supply our CA set only). No CA of our set signs a CA
  of the partner's set. It never holds a CA of the partner's set;
- each leaf chains to one CA of our set, for TLS client and server use, and is
  valid for at least `goat_zenoh_edge_cert_min_valid_seconds`;
- the partner CA file holds exactly one certificate per CA the agreement names
  for the partner, in any order: its `ca_fingerprint` and, on an agreement v2,
  its `ca_fingerprint_next` (ADR 1242). Each is a CA (`CA:TRUE`) valid as long;
  a certificate the agreement does not name, or one held twice, is refused;
- `goat_zenoh_edge_cert_dir` is not held by another peering: its `.peering` file,
  when present, names this partner, and a directory without one is adopted only
  when it is empty or holds nothing but these five files with the checked bytes.

`tasks/certificates-install.yml` writes the files after the role's other checks.
A copy that transfers a file carries the checksum of the bytes checked, so a
source changed since the check fails it.

Keys are installed with mode 0600 and certificates with 0644, in a 0750
directory. A file whose content and mode are unchanged is left alone, so a re-run
restarts nothing; a changed file restarts the edge router once. Before the first
copy the role writes `.restart-pending` in the directory and removes it only
after the edge restarted (or at once when nothing changed): a run that stops in
between, or whose restart fails, leaves it, and the next run restarts the edge.

`tasks/leaf-readback.yml` (run by `peering-leaf-readback.yml`, beside the
republisher role's own) reads the outward and inward leaves from inside the
running edge container with `docker cp`, takes the sha256 and mtime of the
host's files, the container's start time (`docker inspect`, `State.StartedAt`)
and whether `.restart-pending` is in the certificate directory, and writes one
row per leaf to `goat_zenoh_edge_leaf_readback_out` on the controller; it
decides nothing. `goatbuilder federate rotate <partner> ca retire` refuses a
failed read, bytes that differ from the host's file, a pending restart, and a
container that started before its leaf file was written. Test:
`ops/ansible/tests/leaf-readback/test-leaf-readback.sh`, with a stand-in docker.

Test: `ops/ansible/roles/goat-zenoh-edge/tests/test-certificates.sh` mints
disposable CAs with openssl and runs the certificate tasks on localhost, covering
installation, an idempotent re-run, a `--check` run, a replaced leaf, each
refusal, two peerings on one edge, a failed restart and a half-done install, and
the whole role (`tests/main.yml`) for where the check and the install sit.

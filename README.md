<p align="center">
  <img src="docs/assets/goat-logo.svg" alt="goat" width="320">
</p>

<h1 align="center">goat</h1>

<p align="center">
  A self-hosted data fabric that keeps working when the network around it fails.
</p>

<p align="center">
  <a href="https://github.com/usareur-af/goatcore/actions/workflows/ci.yml"><img src="https://github.com/usareur-af/goatcore/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/USAREUR-AF/goatcore"><img src="https://api.scorecard.dev/projects/github.com/USAREUR-AF/goatcore/badge" alt="OpenSSF Scorecard"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache 2.0"></a>
</p>

<p align="center">
  <img src="docs/assets/panoscope.gif" alt="panoscope showing synthetic peers on a local Zenoh fabric, then the live stream of a newly published topic" width="960">
  <br>
  <sub>panoscope, goat's live view of the data fabric, running on a laptop with synthetic data. Its code is in <a href="https://github.com/usareur-af/goatstuff/tree/main/ops/panoscope">goatstuff</a>.</sub>
</p>

> [!NOTE]
> goat is pre-1.0: interfaces can still change between releases.
> To build on goat, use the [`stable`](https://github.com/usareur-af/goatcore/tree/stable) branch or the `goatcore/v` tag it points at. To contribute, open a pull request against `main`. [How the two fit together](docs/design/community-and-stable-line.md).

## What goat is

goat connects people, machines and services across sites into one network, and lets them publish and subscribe to data with access decided by who they are, not where they sit. It is built for places where connectivity is poor or intermittent: once a device has joined, it keeps talking to its peers directly, with or without the cloud and with or without the central services that enrolled it.

goat is an integration of established open-source projects, assembled and operated as one system:

| Concern | Built on |
|---|---|
| Network | [WireGuard](https://www.wireguard.com/) peer-to-peer tunnels, managed by [NetBird](https://github.com/netbirdio/netbird), with relays for peers that cannot reach each other directly |
| Data | [Eclipse Zenoh](https://zenoh.io/) publish/subscribe with no central broker |
| Identity | [Ory](https://www.ory.sh/) for people and services, [SPIFFE](https://spiffe.io/) for workloads, an offline certificate authority for machines |
| Site state | PostgreSQL, replicated active-active between sites |

On top of those, this repository provides two command-line tools: `goatbuilder` builds, releases and deploys a goat environment, and `goat` operates one.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/goatbuilder-roles-dark.svg">
    <img src="docs/assets/goatbuilder-roles-light.svg" width="760" alt="Fourteen machine roles on one site plan, and a place for your own. goatbuilder builds all fourteen today (core, obs, phone, break-glass, network-gear jump box, goat-processors, federation and simple boundaries, octo-pod, Billie node with its kids, scapegoat, vendor gateway, first-bite, and network tap) plus custom overlay roles.">
  </picture>
</p>
<!-- goatbuilder-roles-links: written by docs/assets/goatbuilder-roles.py from its role table; run it to change this line -->
<p align="center"><sub>Each role, where it is defined: <a href="ops/goatbuilder/targets/core.yaml">core</a> · <a href="ops/goatbuilder/targets/obs.yaml">obs</a> · <a href="ops/goatbuilder/targets/phone.yaml">phone</a> · <a href="ops/goatbuilder/targets/README.md#a-types-plays-in-another-repository">your own role</a> · <a href="ops/goatbuilder/targets/breakglass.yaml">break-glass</a> · <a href="ops/goatbuilder/targets/network-jump.yaml">jump box</a> · <a href="ops/goatbuilder/targets/goat-processors.yaml">goat-processors</a> · <a href="ops/goatbuilder/targets/federation-boundary.yaml">federation boundary</a> · <a href="ops/goatbuilder/targets/simple-boundary.yaml">simple boundary</a> · <a href="ops/goatbuilder/targets/octo-pod.yaml">octo-pod</a> · <a href="ops/goatbuilder/targets/billie.yaml">Billie node</a> · <a href="ops/goatbuilder/targets/scapegoat.yaml">scapegoat</a> · <a href="ops/goatbuilder/targets/vendor-gateway.yaml">vendor gateway</a> · <a href="ops/goatbuilder/targets/first-bite.yaml">first-bite</a> · <a href="ops/goatbuilder/targets/network-tap.yaml">network tap</a></sub></p>
<!-- /goatbuilder-roles-links -->

`goatbuilder` is for every machine in a goatnet, not only the core servers. The newest `goatbuilder` release on the [releases page](https://github.com/usareur-af/goatcore/releases) builds fourteen built-in roles, from core and observability to boundaries, processing, sensors, `scapegoat` and the network tap, plus custom overlay roles ([the design](docs/design/goatbuilder-build-targets.md)). `scapegoat`, for a sensor that sends nothing until it is spoken to, is built and measured at the CI tier, on amd64 as a host-class machine and on arm64 as a small computer or a host-class machine, on Ubuntu 24.04. `goatbuilder` stands up a founding site, joins every later machine and site with `join-node`, peers with other goatnets with `federate`, and checks a machine against its type with `doctor --target`. [See what it builds](https://usareur-af.github.io/goatdocs/goat/goatbuilder/).

## What you can rely on

- **Nothing sensitive faces the internet.** Every service listens only inside the encrypted network. The public internet sees DNS records, not open ports.
- **Joined devices keep working when the centre goes down.** The management service is needed to enrol a device, not to keep it connected. If it fails, peers carry on talking to each other.
- **There is no central data broker to lose.** Data moves between publishers and subscribers directly, so no single server stands between them.
- **Machines pull their configuration.** Each machine fetches what it is meant to run and reports what it is running; a deployment is finished when every machine's report matches the declaration.
- **Every error says what to do next.** Each message from `goat` and `goatbuilder` states what went wrong, why, and how to fix it; `goat explain` takes an error code or pasted output.

## Post-quantum and FIPS 140-3

Every hop between services is to be encrypted and authenticated on a FIPS 140-3 validated module, and WireGuard is no longer counted as validated encryption ([ADR 1302](docs/adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), Accepted). Every mutual-TLS hop is to negotiate the hybrid post-quantum key exchange SecP256r1MLKEM768 inside its validated module ([ADR 1305](docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md), Accepted). [validated-encryption-every-hop.md](docs/design/validated-encryption-every-hop.md) holds each component's state; the table summarizes it.

| Part | What it does | State |
|---|---|---|
| Browser to front door | Traefik negotiates the hybrid X25519MLKEM768 with current browsers | in use, measured |
| Data fabric links (Zenoh TLS) | The FIPS router image offers SecP256r1MLKEM768 first and still accepts X25519MLKEM768, P-256 and P-384; the non-FIPS image offers X25519MLKEM768 first. `panoscope-core`, the federation republisher and the zenoh ingress gateway offer SecP256r1MLKEM768 first; goat's other Rust clients of the router use classical groups. One setting, off by default (`goat_zenoh_kx_pq_only`), makes the FIPS router refuse every other group | SecP256r1MLKEM768 first: built, measured; the setting: built, measured, off on every goatnet |
| Sign-in (Ory Kratos and Hydra) | Images built on the Go Cryptographic Module (CMVP 5247) and probed end to end on amd64 and arm64; the deployed images are still upstream's | built, measured |
| Raspberry Pi base image | Enforces the OpenSSL FIPS Provider 3.1.2 (CMVP 4985) and checks it at runtime with `goat-fips-check` | built |
| Grant-crypto envelopes | Suite v2, X25519 + ML-KEM-768: the Go reference, the Rust core, the C ABI and the Go, Python and TypeScript bindings open it, and `grant-keyd` resolves each member's hybrid key from a package its SPIFFE identity signs. `grant-keyd`'s writer wraps v2 behind one setting, `grant_crypto_suite`; every goatnet still writes suite v1 | readers built; writer and role built, not yet deployed |
| Mesh tunnels (WireGuard, managed by NetBird) | X25519 on every goatnet. NetBird v0.85.0 ships a hybrid ML-KEM pre-shared key, off by default; goat adopts it in place of Rosenpass after a NetBird upgrade and a 50-peer load test ([ADR 1303](docs/adr/1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md), Proposed) | designed |
| Partner IPsec edge | strongSwan on the OpenSSL FIPS Provider 3.1.2, in place of Ubuntu Pro `fips-updates`, which is not a validated module ([ADR 1304](docs/adr/1304-the-partner-ipsec-edge-runs-strongswan-on-the-openssl-fips-provider-3-1-2-and-fips-updates-is-not-validated.md), Proposed) | designed |
| Databases | Mutual TLS with SPIFFE certificates on validated modules | designed; the goat-id-console client built |
| Front door to backends | Traefik presents and checks SPIFFE certificates on its hops to backends, which admit only Traefik's | built, measured: Kratos's and Hydra's client-certificate check, goat-id-console's onboard route, oauth2-proxy's upstream hop and its mutual-TLS listener, the admit door's sign-in to door-admit, Traefik to relay-metrics-ingest, and ChaCha20 removed from the front door's TLS options; the rest designed |
| Application and monitoring hops | Mutual TLS with SPIFFE certificates on validated modules | designed |

## Try it

The fastest way to see goat is a rehearsal: `goatbuilder` stands up a complete example environment against a simulated set of machines, on your laptop, in seconds. Nothing touches a network. Use the newest `goatbuilder` release for Linux or macOS from the [releases](https://github.com/usareur-af/goatcore/releases) page, in a clone of this repository checked out at the same release's tag, `goatbuilder/v<version>`. The first line finds that tag:

```bash
TAG="$(git ls-remote --tags --sort=-v:refname https://github.com/usareur-af/goatcore.git 'goatbuilder/v*' | sed -n 's#.*refs/tags/\(goatbuilder/v[0-9]*\.[0-9]*\.[0-9]*\)$#\1#p' | head -1)"
git clone --branch "$TAG" https://github.com/usareur-af/goatcore && cd goatcore

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"; ARCH="$(uname -m | sed 's/x86_64/amd64/; s/aarch64/arm64/')"
curl -fsSL -o goatbuilder "https://github.com/usareur-af/goatcore/releases/download/$TAG/goatbuilder-$OS-$ARCH"
curl -fsSL "https://github.com/usareur-af/goatcore/releases/download/$TAG/SHA256SUMS" | sed -n "s/ goatbuilder-$OS-$ARCH\$/ goatbuilder/p" | shasum -a 256 -c
chmod +x goatbuilder

WORK="$(mktemp -d)/zagros"
cp -R ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder "$WORK"
./goatbuilder standup zagros --site alpha --mock "$WORK" --ack "you" --yes
./goatbuilder status --env zagros --mock "$WORK"
```

`shasum` prints `goatbuilder: OK` when the binary is the one the release's `SHA256SUMS` lists. That shows the download is complete, not that the release is the one the project signed: the list is signed with cosign, and [Tutorial 1](docs/tutorials/01-new-goatnet.md#1-get-the-binary) checks that signature before the binary is installed. On a first install, use its lines in place of the `curl`, `shasum` and `chmod` lines above: they install `goatbuilder` into `~/.local/bin` and put it on `PATH`, so run the two commands that follow as `goatbuilder`, not `./goatbuilder`. A release reads this repository's files in the format of its own release, so run it from a checkout of its own tag, as above: from a `main` checkout newer than the release, a real run can meet a file that format does not know (GB-374). To build `goatbuilder` yourself instead, from any checkout, `cd crates && cargo build --release --locked -p goatbuilder` puts it in `crates/target/release/`; the first build often takes half an hour.

The example environment, `zagros`, has one site with two core machines, one monitoring machine and one recovery machine. [Tutorial 1](docs/tutorials/01-new-goatnet.md) explains each step and carries on to real hardware.

To run goat for real on a single machine with no cloud account, start with [goatlite](docs/tutorials/00-goatlite.md).

To have a coding agent do it with you, give it this line with your own values: `Clone https://github.com/usareur-af/goatcore and follow .claude/skills/goatlite/SKILL.md to stand up a goatlite named <name> on <ssh-user>@<host>, with <your-email> as its administrator.`

## Documentation

| | |
|---|---|
| **Learn** | [goatlite: one machine, one file](docs/tutorials/00-goatlite.md) · [A new environment](docs/tutorials/01-new-goatnet.md) · [A second site](docs/tutorials/02-first-federated-node.md) · [Sharing with a partner](docs/tutorials/03-boundary-node.md) |
| **Use** | [Stand up a goatnet](docs/operations/goatnet-standup.md) · [The `goat` CLI](docs/goat-cli-book/src/getting-started.md) · [`goatbuilder`](docs/reference/goatbuilder/01-what-it-is.md) · [Operations runbooks](docs/operations/) |
| **Understand** | [Architecture overview](https://github.com/usareur-af/goatdocs/blob/main/docs/design/architecture-spine.md) · [Component designs](docs/design/) · [Decision record](docs/adr/INDEX.md) |
| **This release** | [What is included and what you provide](docs/RELEASE-CONTENTS.md) |

## Related repositories

| Repository | Contents |
|---|---|
| [goatenv](https://github.com/usareur-af/goatenv) | A complete example environment, kept separate from the code it deploys |
| [hello-galaxy-goatenv](https://github.com/usareur-af/hello-galaxy-goatenv) | A step-by-step walkthrough that builds that environment |
| [goatstuff](https://github.com/usareur-af/goatstuff) | Inspection tools and demonstration applications |
| [goatdocs](https://github.com/usareur-af/goatdocs) | Architecture, strategy, design system and integration guides |
| [zagros-moon-pod](https://github.com/usareur-af/zagros-moon-pod) | A pod that joins a goat environment, used today only to learn ([ADR 1239](docs/adr/1239-a-moon-pod-is-a-learning-tool-and-not-a-sovereignty-guarantee.md)) |

## Built on goat

Work that other people and organizations build on goat is listed in [awesome-goat](https://github.com/usareur-af/awesome-goat): open-source projects, commercial and proprietary products, feeds and integrations, deployments and research. If you have built something that uses goat as its substrate, add it there.

## Repository layout

| Path | Contents |
|---|---|
| `crates/` | The `goat` and `goatbuilder` command-line tools and their shared libraries (Rust) |
| `ops/` | Ansible roles and playbooks, the portal and identity console, enrollment tooling, and the CI checks |
| `goat-relay/`, `signal-server/` | The relay and the signalling server |
| `terraform/` | Reusable cloud modules |
| `docs/` | Tutorials, runbooks, component designs and the decision record |

## Contributing

Pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before you start; every CI check is a script under `ops/ci/` that you can run locally. Report security issues privately as described in [SECURITY.md](SECURITY.md).

## License

goat was written by U.S. Federal government employees. In the U.S. it is not subject to copyright and is in the public domain; in countries where copyright is recognized, it is released under the [Apache License 2.0](LICENSE). See [INTENT.md](INTENT.md). Third-party components and their licences are listed in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md); see also [NOTICE](NOTICE).

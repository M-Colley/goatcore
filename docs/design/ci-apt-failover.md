# CI apt failover: our own package cache, used only when Ubuntu's mirror does not answer

Status: built (`.github/actions/apt-failover/action.yml`, wired into the jobs below). Status: WIP — gate: the apt-failover selftest workflow passes its forced job on a GitHub runner.

## The job

A GitHub runner installs packages from Ubuntu's archive, through its Azure mirror. When that mirror and the archive do not answer, every job that installs a package fails for a reason that has nothing to do with the change under test. The failover keeps those jobs working on our own copy of exactly the packages CI installs, and uses it only when the mirror is down.

## How it works

`apt-failover` runs right after checkout in each job that installs a package or builds an image that does.

1. It finds the mirror apt is configured with: the first `URIs:` of `/etc/apt/sources.list.d/ubuntu.sources`, following the runner's `mirror+file:` list to its first entry, else the first `deb` line of `/etc/apt/sources.list`.
2. It asks that mirror for what apt fetches first: `dists/<suite>/InRelease` for `<codename>`, `<codename>-updates` and `<codename>-security`, one GET each, with `bash` alone (`probe.sh`, beside the action). Each must answer 2xx and send its whole body within `probe-seconds` (10). Any one failing means the mirror does not answer. An https mirror is judged by a TCP connect. On a runner's mirror this is three requests, about 380 kB, per job that runs the action. It used to be one HEAD of `dists/<codename>/Release`. On 19 Nov 2026 a go-vuln job's mirror answered that HEAD in 1 s and then gave nothing for noble and noble-updates InRelease, and the `apt-get update` after it ran into its 8-minute limit. `ops/ci/test_apt_failover_probe.py` holds the probe to stand-in mirrors on 127.0.0.1: one that serves the three files passes, and a body that hangs, a suite that is silent or answers 404, a mirror that answers HEAD alone, and nothing listening each fail. **Built**, tested against the stand-ins; not measured on a runner.
3. If the mirror answers, nothing changes, and one line says so. That is the normal path. It also exports the mirror it proved, `UBUNTU_MIRROR=<url>` (an http(s) URL of host and path characters only), to the later steps of the job. See "Docker builds on the normal path" below.
4. If it does not answer:
   - it logs in to ghcr.io with the job token, or falls back to an anonymous pull;
   - it pulls the `cache-image` input (`ghcr.io/usareur-af/ci-apt-cache:<date>`, an apt-cacher-ng that serves its baked cache offline). A tag is pulled with a warning that it is not pinned by digest. A pull denied after a successful token login is retried anonymously, for a public package;
   - it runs that image on the host network on port 3142, and waits for it to listen;
   - it replaces the runner's Ubuntu sources with plain ones. A runner reads the archive through apt's mirror method (`mirror+file:/etc/apt/apt-mirrors.txt`), in both `/etc/apt/sources.list` and `ubuntu.sources`, and an update through the cache that way did not finish on a real runner. So it does three things:
     - it copies `sources.list`, `ubuntu.sources` and `apt-mirrors.txt` to `/etc/apt/ci-failover-orig/`;
     - it writes one deb822 `ubuntu.sources`: `http://archive.ubuntu.com/ubuntu/` for `<codename>`, `-updates` and `-backports`, and `http://security.ubuntu.com/ubuntu/` for `-security`, with all four components and the archive keyring. On a non-x86 machine both are `ports.ubuntu.com`;
     - it comments out every line of `sources.list`, so nothing is configured twice.

     A notice says so, and that copying the backup back restores the originals; nothing on an ephemeral runner needs that. The same happens inside a job container;
   - it writes `/etc/apt/apt.conf.d/00ci-failover`, which sends only the Ubuntu archive hosts to the cache:
     - `Acquire::http::Proxy "DIRECT"`;
     - `Acquire::http::Proxy::<host> "http://127.0.0.1:3142"` for archive, security, azure.archive and ports.ubuntu.com, plus the probed mirror when it is another `*.ubuntu.com` host.

     Every other source stays direct: a runner image's Microsoft, PPA and vendor repositories, which the offline cache can never serve. Sending them to the cache made `apt-get update` outlast its bound on a real runner. A notice names the sources left direct. apt's own 20-second timeouts bound an unreachable one, and its warnings do not count against the cache;
   - it sets `proxies.default` in `~/.docker/config.json`, with `httpProxy` at the default bridge's gateway (inside a container, 127.0.0.1 is the container), and `noProxy` covering loopback, the private ranges, `.local`, `.internal`, and the package hosts that are not Ubuntu's archive: Debian (`.debian.org`), Alpine, PPAs (`.launchpad.net`, `.launchpadcontent.net`), packages.microsoft.com, download.docker.com, NodeSource, apt.postgresql.org and HashiCorp. Docker's `noProxy` cannot express "everything but Ubuntu", so a build that fetches over http from a package host not on that list still goes through the cache and fails on failover. It sets no `httpsProxy`, so the https fetches of image builds (PyPI, galaxy, registries) stay direct;
   - it writes `/etc/apt/apt.conf.d/zz-ci-failover-targets`, read after every other apt.conf.d file. It contains `Acquire::Languages "none"`, and turns off (`DefaultEnabled "false"`) every deb index target `apt-config` lists except Packages: translations, Contents (apt-file), DEP-11 and its icons (appstream), and CNF (command-not-found). The update then fetches only InRelease and Packages. On a runner, the cache did not hold some optional files in the form apt asked for (`i18n/Translation-en`, 503 in offline mode), and those failed the update. A miss of InRelease or Packages still fails it, exit 69;
   - it runs `apt-get update` once through the cache, so every later install, with or without its own update, resolves against the cache's indexes. A runner's lists are as old as its image (peering-host-firewall installs nftables without an update). If an Ubuntu source fails that refresh, the step exits 69, "environment", in one line. The refresh does not retry (`Acquire::Retries=0`): the offline cache's answer is final, and apt's retry of an item the cache refused never completes. On a runner, with one retry, a single refused item held the update to its 300 s bound, while the same update without a retry finished in about a second. A warning from the runner image's own third-party https sources is not counted;
   - it exports `APT_FAILOVER=1` to the later steps;
   - one line names the path taken.
5. If the image cannot be pulled, or does not listen, the step fails and says why. The job had no source for its packages either way.

Every networked command is bounded, so the step can never run into a job's timeout:

| Stage | Bound |
|---|---|
| the probe | `probe-seconds` (10) |
| the login | 60 s |
| each pull | 300 s |
| the start | 60 s |
| the wait for the cache | 30 tries |
| `apt-get update` through the cache | 300 s, with apt's own timeouts at 20 s and no retry |

Each bound uses `timeout -k`, so a command that ignores the TERM, as a blocked connect can, is killed. A pull or update that runs out of time is exit 69, "environment", in one line naming the stage. Before that line, when the update through the cache times out or fails on an Ubuntu source, the step log gets a diagnosis:
- apt-get update run again, bounded at 120 s, with `Debug::Acquire::http` and `Debug::pkgAcquire::Worker`, last 80 lines;
- the cache's transfer and error logs, last 40 lines each (on the runner; a job container cannot reach its service's logs). On the failover path, each stage is a timestamped `::notice::` annotation: the probe result, failing over, the pull, the cache listening, the rewritten sources, the sources left direct, and the update's start and end. Annotations are readable on the check run without signing in, unlike the step's log, so they show where the time went. That is at most eight notices, with a warning and an error, within the cap of ten annotations per step. The mirror-answered path prints its one line only.

## When the job token cannot pull the image

The package `ghcr.io/usareur-af/ci-apt-cache` is internal and linked to goatcore. A job reads it with its own token (`packages: read`) only when the package grants the repository access. If it does not, the pull is denied, and the step names the package and says the token has no read access to it.

The fix: in the package's settings, under "Manage Actions access", add the goatcore repository with Read. Or make the package public; the step then also retries anonymously.

The step names which of two failures it met. "denied", "unauthorized", 401 or 403 from the registry means the token cannot read the package: the fix above. "manifest unknown" or "not found" means the registry has no image under that reference: the digest is wrong, or the image was pushed elsewhere. ghcr.io can also answer 404 to a token that has no access, so check the access setting if the digest is right.

## The selftest

`.github/workflows/apt-failover-selftest.yml` proves the failover path on a GitHub runner. Every other job takes the normal path while the mirror answers. The selftest runs on pull requests that change the action, `ops/ci/apt-install-fallback.sh` or the selftest itself, weekly, and by hand.

- **forced** first prints the runner image's apt sources, as a notice. Then it runs the action with `force: true`. That input is for the selftest only. It fails over without probing, maps archive.ubuntu.com, security.ubuntu.com, azure.archive.ubuntu.com and ports.ubuntu.com to `0.0.0.0` and `::` in `/etc/hosts`, and exports `APT_FAILOVER_ADD_HOSTS` (the same as `--add-host` arguments) for docker builds and containers. The job then checks, in order:
  1. the image was pulled with the job token and serves, and the archive hosts do not answer directly;
  2. `apt-get update`, and a reinstall of jq and ripgrep on the runner, through the cache;
  3. a noble image and the 26.04 federation e2e host image (`ops/federation-e2e/host`) build with `--no-cache` and the black holes;
  4. steps 1 to 3 ran to success, and every line of apt-cacher-ng's transfer log is a file served from the cache (`O`). It fails on any other line, on any apt `Err:`, `W:` or `E:` line, and on any line in the cache's error log. It prints the request count.
- **unforced** runs the action as every other job does. While the runner's mirror answers, it checks that nothing changed:
  - no `00ci-failover`;
  - no `proxies` in `~/.docker/config.json`;
  - no `ci-apt-cache` container;
  - no black holes in `/etc/hosts`;
  - neither `APT_FAILOVER` nor `APT_FAILOVER_ADD_HOSTS` set.

  It then checks the one thing the normal path adds: `UBUNTU_MIRROR` is set to an http(s) URL, and an ubuntu:24.04 build given it as a build argument points its sources away from archive.ubuntu.com and security.ubuntu.com and installs a package. It also runs `ops/ci/test_docker_apt_builds_take_ubuntu_mirror.py`. The forced job checks that `UBUNTU_MIRROR` is not set on the failover path.

  If the mirror does not answer at that moment, it warns and skips the checks.

## Docker builds on the normal path

**Built** (not yet measured on a runner while archive.ubuntu.com is slow). The probe judges the runner's own mirror. A docker build of an ubuntu image does not use the runner's sources: its apt goes to archive.ubuntu.com and security.ubuntu.com. A runner can reach those badly while its mirror answers. On 19 Nov 2026, peering-forwarder and peering-host-firewall timed out in their fixture builds on every pull request: fetches gave up about every 40 s, while the action reported the mirror healthy and changed nothing.

So every CI build of an ubuntu image that runs apt takes the mirror as a build argument, `UBUNTU_MIRROR`, through `build_with_mirror_fallback` (below). Its Dockerfile declares `ARG UBUNTU_MIRROR=` and, when it is set, points the `URIs:` of `/etc/apt/sources.list.d/ubuntu.sources` at it, before any apt step. Unset (a local run, or the failover path, where the proxies serve the archive hosts), the image's own sources stay. The builds:

- `ops/ci/test-peering-forwarder-role.sh`, `ops/ci/test-host-firewall-role.sh` and `ops/ci/test-peering-forwarder-e2e.sh` (ci.yml, inline Dockerfiles);
- `ops/e2e/host/Dockerfile`, built by `ops/e2e/hermetic.sh` (deploy-e2e.yml).

Not changed, with the reason held in the test: `ops/bootstrap/first-boot/integration-test/Dockerfile` (no workflow builds it), `ops/federation-e2e/host/Dockerfile` (the local federation test environment; in CI only the forced selftest builds it, through the cache), and `ops/netbird/Dockerfile` (a published image: a release keeps the image's own sources, so what it installs never depends on the runner). Debian images fetch from deb.debian.org and are not affected. `tests/join-node-reach-openssh.sh` builds from debian:13; its ubuntu clients are containers that run apt at run time, not builds, and are not changed here.

**When the mirror dies mid-install. Built, not measured on a runner.** A mirror that answered the probe can stop answering during the build: in run 44643250287, the peering-forwarder and peering-host-firewall fixture builds fetched their indexes from it, then could not connect for any package about two minutes later. So the four builds above run through `build_with_mirror_fallback` (`ops/ci/docker-build-mirror-fallback.sh`), which passes the mirror as the build argument. If that build fails while a mirror is set, it prints a `::warning::` naming the mirror and builds once more with `UBUNTU_MIRROR` empty, the image's own sources. It fails only when both builds fail, and says both failed. A failure costs the time lost to the dead mirror plus one rebuild (about five minutes on #1091's fixtures); a genuine Dockerfile error is also built twice. `ops/ci/test_docker_build_mirror_fallback.py` (the selftest's unforced job) holds the helper to a stand-in docker. **Open:** the mirror dying while the image's own sources are also unreachable fails both builds. That needs the CI apt cache started on demand, which the action does only when its probe fails.

`ops/ci/test_docker_apt_builds_take_ubuntu_mirror.py` (pytest over `ops/ci` in ci.yml, and the selftest's unforced job) fails when a tracked script builds an ubuntu image with apt without `build_with_mirror_fallback`, or passes the mirror to a bare `docker build`, when a tracked ubuntu Dockerfile with apt does not take it and is not exempt, when an exemption no longer names such a Dockerfile, and when the action no longer exports the mirror on the normal path.

`ops/ci/apt-install-fallback.sh` sees the proxy for archive.ubuntu.com once this file is written (or a global `Acquire::http::Proxy` other than `DIRECT`), and then uses the proxy and never rewrites sources. So the two never fight.

Nothing restarts. The docker CLI reads its config on each command, and apt reads its config on each run.

## Where the image is named

The image is named in two places. Swap the pushed digest into both:

1. the `cache-image` input default in `.github/actions/apt-failover/action.yml`;
2. `services: apt-cache: image` of `fresh-ubuntu` in `.github/workflows/goatlite-workstation.yml`.

## Limits of the design

- Under failover, a package the cache lacks makes the step that installs it wait until that step's own `timeout-minutes`, instead of failing at once. apt-cacher-ng in offline mode refuses a miss with 503, which apt treats as transient and retries, and a retried refused item never completes. The action's successful update guarantees every index, not every .deb. `zz-ci-failover-targets` sets `Acquire::Retries "0"` for every apt call without its own `-o`, and overrides `apt-install-fallback.sh`'s `99ci-retries`. But a command-line `-o Acquire::Retries=3`, as most jobs pass, still wins. Those jobs keep it, because it is right while the mirror answers. The selftest, which runs only under failover, passes `Retries=0`.
- The probe checks only the first mirror apt names, the runner's Azure mirror. If archive.ubuntu.com or security.ubuntu.com is down while Azure answers, the action does not fail over. That matters to windows-portability, which reads those two hosts directly.
- The cache image must listen on all addresses, not only 127.0.0.1. Docker builds and containers reach it at the bridge gateway, and a service at its own hostname.
- fresh-ubuntu's service image is pulled on every run, not only on failover.

## Job containers

`goatlite-workstation.yml` `fresh-ubuntu` runs in `container: ubuntu:24.04`. Its steps have no docker CLI, and 127.0.0.1 there is the job container. So the cache runs as the job's `services:` entry `apt-cache` (the same image, named in two places: change both together). The action, given `service-host: apt-cache`, only probes, and on failover points the container's apt at `http://apt-cache:3142` and refreshes the lists through it.

The cost: GitHub fails a job whose service image cannot be pulled, so this one job now pulls our image on every run, also when the mirror is fine. It does so from ghcr.io, with the job token. This is accepted because ghcr.io is GitHub's own registry, which the runner already depends on for actions, and the job reaches the same Docker Hub and GitHub hosts in any case. It needs the package to grant this repository read access, or to be public.

## Sources the proxy cannot serve

An `https://` apt source bypasses the http proxy. One job writes its own:

- `goat-cli-pr.yml` `windows-portability` installs `gcc-mingw-w64-x86-64` from https archive.ubuntu.com and security.ubuntu.com. With `APT_FAILOVER=1`, it writes the same lines with `http://`. The archive keyring verifies every index either way.

The runner image's own extra sources (for example packages.microsoft.com) are not installed from by any job. An unreachable one is only a warning to `apt-get update`.

## What the cache cannot hold

`ci.yml` `python-and-ansible` installs `linux-modules-extra-$(uname -r)` for the runner's running Azure kernel, for its scsi_debug flash test. A cache built on one day holds only that day's kernel. On a newer runner kernel with the archive down, that install misses, and the test fails rather than skips. The cache must be refreshed when the runner kernel changes. The design of that test is the owner's decision, not part of the failover. `federation-e2e.yml` has the same limit for wireguard, and only on a kernel without its own module.

The same holds for a base image. A floating `ubuntu:24.04` released after the cache was built carries newer libraries than the cache holds, and an install through the cache stops with unmet dependencies. Built: the peering-forwarder and peering-host-firewall fixtures (`ops/ci/peering-fixtures/*.Dockerfile`) build from the release the cache was built from, `ubuntu:noble-20261024.1`, by digest; `ops/ci/test_peering_fixture_base_pinned.py` holds them to one pinned base. A new cache moves that digest in the same change.

## Peering fixture images

The peering tests run their containers from images CI pulls by digest, so a test job runs no apt while the fixture has not changed. A slow or dead mirror, and a cache older than the base, then cost the job nothing.

| Part | What it does | Status |
|---|---|---|
| `ops/ci/peering-fixtures/{forwarder-role,forwarder-e2e,host-firewall}.Dockerfile` | the images of `ops/ci/test-peering-forwarder-role.sh`, `test-peering-forwarder-e2e.sh` and `test-host-firewall-role.sh` | built |
| `.github/workflows/peering-fixtures.yml` | job `build` builds each Dockerfile on every event, a pull request included, with no package write; job `publish`, only on main and never for a pull request, rebuilds and pushes `ghcr.io/usareur-af/peering-fixture-<name>:sha-<commit>` and prints the pin command. `ops/ci/test_peering_fixtures.py` fails if a job a pull request reaches holds `packages: write` | built |
| `ops/ci/peering-fixtures.sh image <name> <tag>` | while the Dockerfile is as `ops/ci/peering-fixtures/pin.txt` records it, pulls the image by digest (logging in with `GHCR_TOKEN` when set), checks its revision label and tags it. No image recorded, the Dockerfile changed, or three failed pulls: builds the Dockerfile through `build_with_mirror_fallback`, as before. A wrong revision label fails | built |
| `ops/ci/peering-fixtures/pin.txt` | the published image of each fixture, its commit and a hash of its Dockerfile; written by `peering-fixtures.sh pin <name> <image>@sha256:<digest>` | built; records the images main published: `forwarder-e2e` from `87a7ff98` (run 47056117198), `forwarder-role` and `host-firewall` from `418a4210` (run 50082262796) |
| `ops/ci/test_peering_fixtures.py` | the script against a stand-in docker: pull while unchanged, build when changed, unpinned or unpullable, refuse a wrong label | built |

`PF_E2E_IMAGE`, when set, builds the e2e fixture's Dockerfile from that base instead. Dependabot watches `ops/ci/peering-fixtures`; a base it moves past the cache builds only while Ubuntu's mirror answers, and publishing from main makes the test jobs independent of both again.

## Wired jobs

- `ci.yml`: go, python-and-ansible, python-tests-shards, peering-forwarder, peering-host-firewall, bats-bash32.
- `go-vuln.yml`: go-vuln.
  Its federation-standup-python job installs no apt package, so it has no failover step.
- One job each:
  - `federation-bundle.yml` bundle;
  - `federation-republisher.yml` test;
  - `deploy-e2e.yml` hermetic;
  - `goatbuilder-pr.yml` host;
  - `goat-cli-pr.yml` windows-portability;
  - `signal-server.yml` test;
  - `enrollment.yml` unit;
  - `grant-crypto.yml` portal-mint-conformance;
  - `wg-cp0-accessor.yml` unit;
  - `wg-cp0-mesh-reach.yml` unit;
  - `docs-i18n-currency.yml` currency;
  - `docs-picker-e2e.yml` picker;
  - `_release-binary.yml` docs;
  - `sovereign-pki-registry.yml` check-sovereign-pkis;
  - `zero-saas-recipes.yml` local-registry;
  - `goatlite-vm-image.yml` build;
  - `netbird-mgmt.yml` build;
  - `goatlite-workstation.yml` fresh-ubuntu;
  - `id-console-web-e2e.yml` e2e (Playwright's `install --with-deps`);
  - `portal-web-e2e.yml` e2e (the same).
- `federation-e2e.yml` (two-sovereigns) is maintained by the test environment, which added the step there.

Each job that pulls the image has `packages: read`. Where its workflow set only `contents: read` at the top, the job now sets `contents: read` and `packages: read`, and nothing else is widened. Where a workflow has no permissions block, the wired job keeps its defaults, except the two Playwright e2e jobs, which now set `contents: read` and `packages: read`.

## Not built

- A cache that answers a miss with 404 rather than 503 (a small front proxy, or an apt-cacher-ng change), so apt fails at once at any `Acquire::Retries`. This is for the fuller cache image after 0.5.2.
- The cache refresh when the runner image's kernel changes.
- An arm64 build of the cache image for `netbird-mgmt`'s arm64 runner. On that runner a failover pull of an amd64-only image fails, and only when the mirror is down.

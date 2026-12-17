# Security policy

goat handles identity, authentication and encrypted transit at the boundary between edge and cloud. Security reports are prioritised over feature work.

## Reporting a vulnerability

**Do not open a public issue or pull request to report a vulnerability.**

**[Report a vulnerability privately](https://github.com/USAREUR-AF/goatcore/security/advisories/new)**

You can also open the reporting form from this repository's *Security* tab by selecting *Report a vulnerability*.

Reports are private and accessible to repository administrators, organization owners, security managers, the reporter, and collaborators explicitly added to the advisory. Being listed in `CODEOWNERS` does not itself grant access. Reports remain private until an authorized maintainer publishes the advisory. See [GitHub's advisory permissions](https://docs.github.com/en/code-security/reference/permissions/repository-security-advisory) for details.

Include: a description of the issue and its impact; reproduction steps or a proof of concept; the affected versions, commits or deployment surfaces; whether you have shared it elsewhere.

### Where development happens

goat is developed in a private repository, and this public repository is its mirror. Reports still go to this repository's private vulnerability reporting, above. Fixes are written and tested privately and reach this repository when they are disclosed.

## What to expect

| Step | Target |
|---|---|
| Acknowledgement | 3 working days |
| Triage and severity | 7 working days |
| Fix or mitigation for a confirmed high or critical issue | 30 days, with a coordinated disclosure date agreed with you |
| Public advisory | when the security release carrying the fix is published (see below), crediting you unless you prefer otherwise |

### How a fix is released

Security fixes are released together, in a security release, in this order:

1. **Fix.** Each confirmed issue gets a draft advisory, a severity and an owner. The fix is written and reviewed privately, with its tests run in private CI. Nothing about it is pushed to this repository yet.
2. **Batch.** The fixes that are ready by the release's cut-off go into one release, built privately. A fix that is not ready goes into the next one.
3. **Deploy.** The maintainers deploy that build to the environments they operate, one at a time, and verify each, before anything is public.
4. **Disclose.** In one step: the fixes merge to `main`, the release is tagged and published, and every advisory in the release is published with its patched version. One changelog entry lists them.

The published advisories are how partners and operators of other goat deployments are told. Each advisory names the release that fixes it and any workaround for those who cannot upgrade at once. If an issue is being exploited or becomes public before its release, the release is made at once with the fixes that are ready.

### The urgent form

When one confirmed issue cannot wait for the next security release, its fix is released alone, in the urgent form ([ADR 1340](docs/adr/1340-an-exposed-component-is-switched-off-within-ten-minutes-and-patched-on-every-goatnet-within-the-hour.md)).

| Rule of the security release | In the urgent form |
|---|---|
| Fixes are batched to a cut-off | one fix to one component, released alone |
| Deployed to one environment at a time, each verified | deployed to the first environment of the release ladder, checked once the component is up, then to every other environment together |
| A second owner reviews the fix and approves the build | kept |
| The build is private and nothing about the fix is public before disclosure | kept |
| Advance notice, and the disclosure date agreed with the reporter | kept, as described below |

A person starts the urgent form; nothing starts it automatically. A component that cannot be rolled back by redeploying its previous version is updated only after its owner confirms that its declared restore point is current. The release's record stays private, because it names people and hosts. After the advisory is published, the fix goes through the release ladder like any other change.

### A defect in an upstream project

When goat is affected by a defect in a project it builds on, we report it privately to that project and tell it the date we intend to publish. Our own advisory then covers goat's exposure and leaves the detail of the defect to the upstream project's advisory. If the upstream project asks us to wait, we hold our public advisory and public fix for up to one month from our report. We do not hold longer: the fix lives in an open repository where related work must merge, and the people who run goat deployments would stay on a known defect.

## Scope

In scope: the code in this repository and the images and release artifacts built from it. Out of scope: the upstream projects goat assembles (NetBird, Zenoh, Ory, SPIRE, Postgres, WireGuard) — report those to their maintainers, and tell us too if goat's integration is affected; any deployment you do not own.

## Safe harbor

If you research and report a vulnerability in good faith under this policy, we consider your research authorized. We will not pursue or support legal action against you for it. If a third party takes action against you for research that followed this policy, we will make known that it was authorized.

Good faith means you:

- test only the code and release artifacts in this repository, or a goatnet you run yourself;
- stop once you have shown the vulnerability, and access, change or keep no data beyond what shows it;
- do not degrade any service, and do not test a deployment you do not own;
- keep the details private until the advisory is published.

A goat deployment belongs to its operator, whose own policy decides whether you may test it.

## Verifying a release, and the project's supply-chain practices

Every release page lists its assets and prints the commands that verify them: a checksum file, a keyless cosign signature over it, and for the components that sign per asset, a signature per file and a build provenance file. [docs/design/openssf-scorecard.md](docs/design/openssf-scorecard.md#release-signatures-and-provenance) says which components carry which files. The same page records the project's [OpenSSF Scorecard](https://github.com/ossf/scorecard) result per check and how dependency advisories are handled.

## Supported versions

Pre-1.0, the latest tagged release of each component is supported. Fixes land on `main` and are released by tag.

## Advance notice for operators of goat deployments

Registered members of the goat user community can receive advance notice of a vulnerability before its public advisory. A recipient receives, privately, the advisory text, the fix as a patch, and fixed images and binaries built from it, so the deployments they operate are patched by the time the advisory is published.

**When it is used.** Only for a vulnerability in this repository's own code that is not already public or easily discoverable, and only once a fix exists. A vulnerability in a dependency that already has a public advisory is handled in the open, through the normal dependency update.

**Timing.** The advance-notice window sits inside the coordinated disclosure date agreed with the reporter and never moves that date. It is 7 days from the notice by default, may be extended once to 14 days, and always ends at the agreed disclosure date or earlier. The advisory is published at once, ending the window, if the vulnerability is found being exploited, becomes public, or is disclosed by anyone who received notice.

**What a recipient may do during the window.** Deploy the fix to the deployments they operate, and share the notice with the people who operate them. They may not discuss the vulnerability publicly, publish the patch or the fixed artifacts, or share them with anyone outside those deployments.

**Who receives notice.** Administrators may grant access to registered members of the goat user community who need advance notices and can act on fixes. A registered member has completed onboarding in one of the community environments the goat maintainers operate and has a current registration.

You can optionally share your GitHub username at registration. An administrator can explicitly approve a read invitation to the private advance-notice repository during onboarding review or from an existing onboarding record. The portal shows the person and GitHub profile for the administrator to confirm ownership. A review-stage invitation sends after successful provisioning. Recipients receive each notice by e-mail. Access ends when the registration ends. The console tracks removal of direct private repository access and pending invitations on the departure. Organization owners resolve any inherited access or cleanup the console cannot verify.

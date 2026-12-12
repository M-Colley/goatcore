# ADR 1337 — The interactive decoy tier is a labyrinth of microVMs on a host with no route to a goatnet, and each intruder's world is drawn at random

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-12 |
| Repo scope | goat core (`docs/design/deception-labyrinth.md`; when built: `ops/labyrinth/`, `ops/ansible/roles/labyrinth-host/`, `ops/ansible/roles/labyrinth-door/`, the `labyrinth-entry` kind in `ops/decoy/decoy.py`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1326](1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md) (connections between a goatnet's machines ride NetBird; the door link of decision 3 runs outside it, to a machine of no goatnet) · [ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md) (decoys, the responder, the alert chain) · [ADR 0800](0800-open-source-edr.md) (EDR) · [ADR 1123](1123-client-demand-must-not-amplify.md) (client demand must not amplify) · [ADR 1185](1185-no-default-all-to-all-standup-applies-declared-acl.md) (declared access rules) · [ADR 1220](1220-public-base-images-by-role-overlay-supplies-its-own.md) (the overlay supplies its own) · [ADR 1333](1333-threat-indicators-travel-between-goatnets-as-a-released-fabric-topic-and-a-receiving-goatnet-treats-them-as-advice.md) (indicators are advice) · [`deception-labyrinth.md`](../design/deception-labyrinth.md) |

## TL;DR (for a layperson)

A goatnet's fake keys and fake notes can now lead an intruder to fake computers they can log in to and appear to take over. Those computers are small virtual machines on a separate box that is connected to nothing real, and each new machine, file and neighbor is created at the moment the intruder reaches for it. Every intruder gets a different fake world, chosen by chance, so nobody can learn in advance what the fake one looks like, even by reading our code. While the intruder explores, the operator on call has been paged and every step is recorded. Had we used ordinary containers, or put this on a machine that also does real work, one software flaw could turn the trap into a way in.

## Context

The decoys of ADR 1247 answer requests: a name resolves, a web endpoint replies, a token is refused in a way that invites another try. An intruder who wants a shell gets none, so the record ends at the first login attempt, and what the intruder would do on a host (which escalation, which tool, where next) is never seen.

Giving an intruder a shell is the most dangerous thing a deception layer can do. The Honeynet Project's rule for such systems is that stopping the system from harming anything comes before capturing data. A shell on any machine of a goatnet, however confined, shares that machine's kernel and network with real services.

Intruders are increasingly AI agents that can read this public repository first. One honeypot study reports such agents typically replying within 1.7 seconds of a command's output ([Reworr and Volkov](https://arxiv.org/abs/2410.13919)). A decoy environment that is the same every time is learned once and avoided from then on. Emulated shells, including those played by a language model, are slow (2 to 4 seconds per command for most models in [LLMHoney](https://arxiv.org/abs/2509.01463)) and are identified by their protocol libraries ([Vetterl and Clayton](https://www.usenix.org/conference/woot18/presentation/vetterl)).

## Decision

1. **The labyrinth is the interactive tier of the decoy layer.** It is a set of fake goat hosts an intruder can log in to, escalate on and move between. It is a detection and observation tier and never a control. ADR 1247's decisions apply to it, including that no text tries to override an agent's instructions.
2. **It is entered only through a decoy.** A planted document names a decoy host, a door port and a decoy credential (a new decoy kind, `labyrinth-entry`). No legitimate path leads in. The first connection is a decoy touch and pages through the existing `DecoyTouched` chain.
3. **The door is a byte copier on the goatnet side.** It runs on the decoy responder's host under the same confinement, accepts connections for decoy names on declared ports, and opens connections to the labyrinth host and nowhere else, enforced by an nftables rule on its user and tested on every deploy. The labyrinth never opens a connection toward a goatnet. The door's link carries only an intruder's input and the labyrinth's replies.
4. **The labyrinth host belongs to no goatnet.** It is a dedicated x86 machine with KVM, or a cloud instance in an account that holds nothing else. It is not a mesh peer and holds no NetBird key, SPIFFE identity, trust bundle, cloud role, real credential or real data. The role refuses to install on a machine that has any of them.
5. **The isolation boundary is hardware virtualization.** Every machine an intruder can reach, and every program that parses an intruder's input, runs in a Firecracker microVM under the jailer, with virtio network and block devices only. Shared-kernel containers appear only inside a microVM, as part of the scenery.
6. **Egress is denied by default at three places:** each world's network namespace has no uplink; the labyrinth host's firewall drops all output; the network outside the host admits the door only. The deploy tests the first two by attempting connections and fails if one succeeds.
7. **A kill switch exists on each side.** Stopping the door on the goatnet side ends every session. A command on the labyrinth host destroys every world. A drop counted against a labyrinth host user, or an abnormal exit of a Firecracker process, runs it automatically and pages.
8. **Hosts appear when they are needed, from a pool.** Scans, name lookups and service requests are answered by one responder per world that computes replies. A host becomes a virtual machine at the first SSH login to it, by giving a blank running machine that host's disk and identity. The design target is an SSH banner within 150 ms; it is unmeasured.
9. **Shells and escalations are real.** A host machine runs a stock kernel, OpenSSH and `sudo`. The planted misconfigurations work, and the intruder becomes root on a machine that is root over nothing. No shell is emulated.
10. **Each world is drawn at random.** A world's seed is 256 bits of fresh randomness, stored under a world identity that the door computes. Host names, topology, credentials, escalation paths, file contents and the machine details a sandbox check reads are all drawn from that seed. The code, the templates and the keys give the distribution and no value of a world not yet created.
11. **A world is consistent for its intruder and is not repeated.** The same decoy and source return to the stored world, including what the intruder wrote, until the retention period ends. No other world shares its values.
12. **Content is procedural. A language model is optional and local.** It may draft template prose offline, and may back an open-ended fabricated service inside the labyrinth, with replies cached per world. It is never in the path of a shell command, a file read or a network reply.
13. **The record is taken by the labyrinth host, outside every microVM:** a wire capture of each world's bridge and of the door link, copies of each host disk, and the terminal transcript that the front machine emits and the host copies out within a second. The transcript is checked against the wire capture, and a mismatch pages. Counters reach the goatnet through a collector that the goatnet side opens and that accepts a fixed list of series. Recordings stay in the labyrinth and are treated as hostile input.
14. **Captures become detections by a person's decision.** A recorded technique is a candidate EDR rule, tested by replaying the recording. Addresses and client fingerprints are candidate indicators. Nothing is blocked or published automatically (ADR 1333).
15. **Every resource is capped per world and in total,** and a cap shows to the intruder as an ordinary failure.
16. **Resistance to recognition is tested.** The invariants, repetition, detection-tool, classifier, blind-agent and timing tests of the design document run on every change to the generator or the guest images, against reference hosts of the synthetic goatnet.
17. **The labyrinth never acts on the intruder.** It sends replies on connections the intruder opened and nothing else.
18. **The mechanism is public and its use is private,** as in ADR 1247 decision 13.
19. **Programs that interpret an intruder's input hold no key and no record.** goat's own parsers (the responder and the generator) run in a stage machine that holds one world's seed. Stock OpenSSH runs in a separate front machine that holds that world's SSH keys. The labyrinth key is on the door host only; the labyrinth host holds no key derived from a goatnet's deception seed.

Build state: designed, not built. The stages and the first slice are in [`deception-labyrinth.md`](../design/deception-labyrinth.md) §9.

## Alternatives considered

- **Containers as the boundary (runc, or gVisor).** Rejected. A container shares the host kernel with the intruder, so one kernel flaw is an escape. gVisor narrows that with a user-space kernel, but it is not hardware virtualization unless its optional KVM platform is used, and its emulated kernel is itself recognizable.
- **A shell played by a language model (shelLM, HoneyGPT, LLMHoney).** Rejected. LLMHoney reports 2 to 4 seconds per command for most models, the cost is paid per request, and an emulated shell fails on the first command the model handles wrongly. A real kernel is exact and immediate.
- **An emulated SSH server (Cowrie's shell mode).** Rejected: emulated protocol stacks are identified from one packet (Vetterl and Clayton, 2018).
- **Running the labyrinth on the decoy responder's host, or any goatnet host.** Rejected. An escape would land on a machine with a mesh identity. A separate machine makes an escape land on nothing.
- **Booting a virtual machine per move.** Rejected: a cold boot is at most 125 ms to guest init by [Firecracker's specification](https://github.com/firecracker-microvm/firecracker/blob/main/SPECIFICATION.md), plus the guest's own start-up to a login, which is unmeasured, and all of it would fall inside the intruder's wait. A pool of running blank machines moves that cost before the connection.
- **A deterministic world computed from the seed alone,** as the ADR 1247 responder computes its answers. Rejected for this tier: anyone who obtained the seed and templates could compute the world and teach an agent to recognize it. Fresh randomness per world removes that, at the cost of storing a 32-byte seed per world.
- **Counted outbound connections,** as second-generation honeynets allowed so that intruders could fetch their tools. Rejected: any outbound path is a way to harm a third party. Tools arrive over the intruder's own connection and are captured there.
- **Hidden prompts or exploits aimed at the intruder's agent or machine (Mantis).** Rejected: it is an attack on a machine that may belong to another victim, and ADR 1247 already refuses instruction-override text.
- **QEMU, or Cloud Hypervisor, as the monitor.** QEMU is rejected for its device surface. Cloud Hypervisor is held as the alternative: its guests look more like a general cloud machine, with a larger device surface than Firecracker's.
- **A generator inside the guest, or a file system shared from the labyrinth host.** Rejected: the first puts the generator and its key where the intruder is root, the second puts a parser of intruder input outside hardware virtualization.

## Consequences

**Positive.** A goatnet sees what an intruder does after a login: the technique, the tool, the route. On-call is paged at the first step and the intruder spends its time on machines that hold nothing. Captured techniques are tested as detection rules against their own recordings. An intruder who knows the design must doubt every real goat host.

**Negative.** A goatnet that enables the tier owns a dedicated host and link, a larger private template set, and pins for Firecracker, a host kernel and several guest images that must be rebuilt when an advisory names one. The door is a goatnet process that exchanges bytes with a hostile environment; it interprets none of them, and its link runs outside NetBird, to a machine that is not the goatnet's (ADR 1326). An intruder who inspects the hardware learns the host is a Firecracker guest. Residual risk: a chain of a monitor flaw, a host kernel flaw and a flaw in the door link's far side would be needed to reach a goatnet; the layers are in the design document §4.

## Assessor view (SCA-R)

The labyrinth is a deception capability under SC-26 (decoys) and SC-30 (concealment and misdirection), with SC-35 for the external-facing door when built, and it supplies SI-4 (system monitoring) and IR-4 (incident handling) with a record of intruder actions. Its boundary protection is SC-7: a dedicated host outside the authorization boundary's data paths, default-deny egress enforced at three points and tested on each deploy (CA-7), and SC-39 process isolation by hardware virtualization. It holds no organizational data and no authenticator of the goatnet (IA-5), and no key derived from the goatnet's deception seed, so its compromise discloses templates and records only. The one connection from the accredited boundary to the labyrinth is initiated from inside, is restricted by firewall rule to one address and port, and ends on a machine outside the goatnet, so ADR 1326's rule for connections between the goatnet's machines does not cover it; decision 3 states its limits. Residual risk is a multi-layer escape; the compensating controls are the absence of any credential or route on the labyrinth host and the kill switch on the goatnet side. No waiver is needed.

## Trigger conditions for revisit

- A published guest-to-host escape of Firecracker or KVM that the pinned versions cannot be moved past within the goatnet's patch period.
- The classifier or blind-agent test shows the Firecracker marks alone identify the labyrinth: move the guests to Cloud Hypervisor.
- Stage 1 measures the SSH banner for a new host above 500 ms at the 99th percentile on the target hardware.
- A deployment's legal advice forbids recording an intruder's session in its jurisdiction.
- A goatnet needs intruders to fetch second-stage tools to be observed: a fabricated mirror inside the labyrinth is considered, never real egress.

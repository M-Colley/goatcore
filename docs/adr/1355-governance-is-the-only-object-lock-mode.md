# ADR 1355 — GOVERNANCE is the only Object Lock mode

| Field | Value |
|---|---|
| Status | Accepted — built for the cold-storage role and the offload script. Not built: the same refusal in the `minio` role, whose runtime-detection bucket still defaults to COMPLIANCE; the break-glass identity; an administrator policy without the bypass (decision 2). Design: [`audit-cold-storage-offload.md`](../design/audit-cold-storage-offload.md) |
| Date | 2026-12-17 |
| Repo scope | goat core (`roles/cold-storage-bucket`, `roles/minio`, `ops/scripts/offload-to-cold.sh`) |
| Amends | [ADR 0811](0811-audit-log-integrity.md) (the lock mode of the storage tier, online and archive) |
| Supersedes | [ADR 1222](1222-object-store-moves-from-minio-to-rustfs.md) in part: the COMPLIANCE delete refusal that decision 2 requires of the object store |
| Superseded by | — |
| Related | [ADR 0822](0822-wide-event-observability-otlp-openobserve.md) (the telemetry bucket, which has no lock) |

## TL;DR (for a layperson)

goat keeps audit records in storage that refuses to delete them until a set date. That storage
offers two kinds of lock. Under the stricter kind nobody can remove a record early, so a full
disk stays full and new records are turned away. goat now uses only the other kind: it refuses
everyone except the few identities that hold a special permission. The oldest records can then
make room for new ones, and ordinary accounts still cannot erase anything.

## Context

S3 Object Lock has two modes. Under COMPLIANCE no identity, the store's root credential
included, can delete a locked object version or shorten its lock. Under GOVERNANCE the lock holds
for every identity except one granted `s3:BypassGovernanceRetention`.

ADR 0811 asked for COMPLIANCE. The online audit bucket already moved to GOVERNANCE so that the
eviction service can remove the oldest records when the bucket nears its limit. COMPLIANCE stayed
on the cold-storage buckets and on the runtime-detection bucket. All of them can share one disk
with the online audit bucket, so a COMPLIANCE lock on any of them can hold that disk full until
the lock ends, and the store then refuses new audit records.

## Decision

1. **Every bucket that has Object Lock uses GOVERNANCE.** The roles and `offload-to-cold.sh`
   refuse any other mode before they change anything.
2. **The bypass permission belongs to two identities only:** the eviction service, scoped to the
   buckets it manages, and one break-glass identity. No everyday administrator and no service
   that writes or reads records holds it.
3. **The lock period is a floor.** Only those two identities can remove a record before it ends.
4. **A bucket without a lock stays without one.** The telemetry bucket (ADR 0822) is not an
   audit record.
5. **Existing COMPLIANCE locks run out on their own.** Setting the bucket default to GOVERNANCE
   changes the lock of new objects only. An object written earlier keeps its COMPLIANCE lock until
   its own retain-until date.
6. **The object-store conformance test proves GOVERNANCE:** a delete and a shortened lock are
   refused to an identity without the bypass and allowed to one that holds it. It no longer has
   to prove that COMPLIANCE refuses root.

## Alternatives considered

| Option | Why not chosen |
|---|---|
| COMPLIANCE on the cold-storage tier only | The cold-storage bucket is on the same disk as the online bucket today, so its locks can still fill that disk |
| COMPLIANCE with short lock periods | A burst of records fills the disk within any period, and nothing can free the space until the period ends |
| No Object Lock, access policy only | One wrong policy would let an everyday account delete records; the lock refuses the delete even when the policy allows `s3:DeleteObjectVersion` |

## Consequences

**Positive.** Space can always be freed, oldest records first. One lock mode has one set of tests
on every object store goat supports.

**Negative.** An identity that holds the bypass can delete records before their lock ends, and so
can the store's root credential. The control is therefore who holds those credentials, and an
alert on each use of the bypass.

## Assessor view (SCA-R)

Supports AU-9 (protection of audit information) and AU-9(4) (access by a subset of privileged
users): the lock refuses deletion to every identity without the bypass, and the bypass is held
apart from everyday administration. Supports AU-5 (response to audit logging process failures):
the oldest records are overwritten instead of the store refusing new ones. AU-11 retention is the
lock period plus the size of the store. The residual risk is misuse of a bypass identity; the
compensating controls are its separation from everyday accounts and an alert on its use.

## Trigger conditions for revisit

- An authorization requires storage that no identity can erase. Meet it with a separate store on
  separate disks, so its locks cannot fill the disk the online buckets use.
- An object store goat supports stops enforcing GOVERNANCE against an identity without the bypass.

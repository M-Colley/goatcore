# Phoenix endpoints: evidence before a machine re-enrols

| Field | Value |
|---|---|
| Status | **Built in part.** `goatbuilder endpoint-evidence verify` (`crates/goatbuilder/src/endpoint_evidence.rs`) is built: the `goat-endpoint-evidence/v1` record, its check against the extract, the known-good media list and the eviction, the verdicts, the refusal (GB-676) and the `goat-endpoint-verdicts/v1` record. Unit-tested on generated keys and records; not measured on a real rebuild. **Designed, not built:** TPM quote verification and attestation-key registration, the import's use of the verdicts (a machine without an accepted verdict stays in the hold group), and network gear and firmware (reflash records and accepted risks on the review page). It builds part of decision 6 of [ADR 1319](../adr/INDEX.md) |
| Companions | [`phoenix-root-of-trust.md`](phoenix-root-of-trust.md) (the signed records this one follows, §5); [`phoenix-import.md`](phoenix-import.md) (the import, its hold group and validation record) |
| Audience | Whoever records how a device was made clean during an eviction rebuild, and whoever wires the verdicts into the import |

## 1. What the check is

In an eviction rebuild a laptop, phone, field device or server rejoins only after it is reinstalled from
known-good media, or proves with its hardware that it booted known software (ADR 1319 decision 6).
Otherwise it stays held: its peer stays in the import's hold group and no leaf is minted. A person who
is on `goatnet_rebuild_approvers` records each reinstall in a signed record, and
`goatbuilder endpoint-evidence verify` gives each record its verdict.

```
goatbuilder endpoint-evidence verify <FILE>... --env <ENV> --extract <EXTRACT> \
    --scope <SITE,...> --compromised-since <TIME> [--json]
```

`<EXTRACT>` is the site's signed extract (`goat-site-extract/v1`). The verb reads the checkout, the
extract and the records, and changes nothing.

The extract decides which machines are eligible, so the verb authenticates it before it reads a
record, as the import verifies it: `<EXTRACT>.sig` must verify over the file's exact bytes for the
extract's `signer`, in namespace `goat-site-extract`, against the approvers of the extract's site
(read as for the records, §2). The extract must also have been read at the hub (`source` is `hub`)
and signed for this eviction: `mode` is `eviction`, its `scope` and `compromised_since` are
`--scope` and `--compromised-since`, and its site is in that scope. Any other extract refuses the
whole check with GB-676, before any verdict.

## 2. The record

A JSON file, signed beside it as `<FILE>.sig` with
`ssh-keygen -Y sign -n goat-endpoint-evidence -f <key> <FILE>` by the approver it names as `recorder`.
It is read as every rebuild record is ([`phoenix-root-of-trust.md`](phoenix-root-of-trust.md) §5): the
signature must verify for the recorder against `goatnet_rebuild_approvers` in this namespace (the
extract's site group, `group_vars/<site>_hosts`, else `group_vars/all`, as the import reads it; a file of
either that cannot be read or parsed, or a group directory that is there and cannot be listed, refuses the
check (GB-676) rather than letting a lower file's older list stand; a site that is not a
plain name of letters, digits, `-` and `_` is refused with GB-242, as is an extract whose `goatnet` is
not `--env`), and
`env`, `scope` and `compromised_since` must be this eviction's, with `time` after `compromised_since`.

| Field | Value |
|---|---|
| `schema` | `goat-endpoint-evidence/v1` |
| `env`, `scope`, `compromised_since`, `time` | the eviction the record is for, and when it was made |
| `recorder` | the approver who signs it |
| `extract_sha256` | SHA-256 of the extract file the machine comes from |
| `element` | `{kind, id}` of the machine as the extract's `machines` names it (`slot` or `mesh_peer`) |
| `evidence` | `fresh_install`, or `tpm_quote` |
| `media_sha256` | for `fresh_install`: SHA-256 of the installation media |
| `device` | `{name, model}`, for the review page |

## 3. The verdict

| Evidence | Accepted when | Otherwise |
|---|---|---|
| `fresh_install` | the record holds (§2), `extract_sha256` is this extract's, the element is one of its machines, and `media_sha256` is on `goatnet_known_good_media` | held, with the reason |
| `tpm_quote` | never yet: quote verification is designed, not built | held: "attestation is not built" |

`goatnet_known_good_media` is a list in `group_vars/all`, each `{name, sha256}`, read from the files in
Ansible's precedence; a `group_vars/all` file that cannot be read or parsed, or a `group_vars/all/`
directory that cannot be listed, refuses the check (GB-676) rather than letting a lower file's older list stand; an entry of another
shape refuses the run (GB-676). An empty or missing list accepts no fresh install.

Every record accepted: exit 0. Any record held: refused with GB-676 (exit 1), naming each held machine.
`--json` prints one canonical (RFC 8785) `goat-endpoint-verdicts/v1` object, `{schema, env, verdicts:
[{file, element, verdict: accepted|held, reason}], accepted}`, for the import's validation record, where
each verdict becomes that machine's `endpoint_attestation` check row.

## 4. What is designed, not built

- **TPM quote.** A TPM 2.0 quote over measured-boot PCRs, its `extraData` equal to the re-enrolment
  intent's nonce, signed by an attestation key registered at the device's first enrolment, each PCR
  matching a reference value in the configuration.
- **The import.** A machine element without an accepted verdict stays in `netbird.rebuild_hold` and gets
  no re-enrolment intent; the verdicts go into the validation record.
- **Network gear and firmware.** Switches, routers, firewalls and BMCs: a reflash record against an
  image digest or vendor signature in the configuration, or a line on the review page (device, model,
  owner, reason) as an accepted risk, approved with the page.

# grant-crypto wire format

The normative, language-neutral description of what travels on the wire, so independent implementations (the Go reference here, a future Rust implementation at the consuming peers, others) interoperate and cannot silently drift. See `docs/design/grant-keyed-encryption.md` for the mechanism and [`CRYPTO-REVIEW.md`](CRYPTO-REVIEW.md) for the review scope.

## Suites (crypto-agility)

Every structure carries a `suite` identifier, **bound into the AEAD additional-authenticated-data (AAD)** of the structure it labels, so a suite cannot be silently downgraded and an implementation that does not recognise a suite fails closed rather than misparsing.

| Suite id | Status | Payload AEAD | DEK wrap |
|---|---|---|---|
| `v1-ecdh-p256` | **built; readers open it, writers emit it** | AES-256-GCM | ephemeral-static ECDH P-256 → HKDF-SHA256 → AES-256-GCM |
| `v2-x25519-mlkem768` | **built; readers open it (Go reference, Rust core, C ABI, Go/Python/TS bindings); grant-keyd writes it under `grant_crypto_suite` v2; no goatnet writes it yet** | AES-256-GCM | X-Wing (ML-KEM-768 + X25519) → HKDF-SHA256 → AES-256-GCM |

**v2 hybrid wrap** (Go: [`envelope/xwing.go`](envelope/xwing.go), `WrapDEKHybrid`/`UnwrapDEKHybrid` in [`envelope/dek.go`](envelope/dek.go); Rust: [`sdk/core/src/pqc.rs`](sdk/core/src/pqc.rs)). The KEM is **X-Wing**, the hybrid MLKEM768-X25519 of `draft-ietf-hpke-pq` (KEM id 0x647a; the construction of `draft-connolly-cfrg-xwing-kem` with the label hashed last). It runs an ML-KEM-768 encapsulation and an X25519 exchange and combines them as `ss = SHA3-256(ss_M ‖ ss_X ‖ ct_X ‖ pk_X ‖ label)` (label = the 6 bytes `5c2e2f2f5e5c`), so the key stays secret if either KEM holds. Keys: the private key is a 32-byte seed; SHAKE256(seed) gives the 64-byte ML-KEM-768 seed `d ‖ z`, then the 32-byte X25519 private key. The public key is `pk_M (1184 B) ‖ pk_X (32 B)` = 1216 B; the ciphertext is `ct_M (1088 B) ‖ ct_X (32 B)` = 1120 B. Wrap: `KEK = HKDF-SHA256(ikm = ss, salt = none, info = "grant-crypto/dek-wrap/v2")`; `wct = AES-256-GCM(KEK, nonce, DEK, AAD)` with the AAD built exactly as v1's wrap AAD over (suite, X-Wing ciphertext, recipient public key). On the wire a v2 wrapped entry is the same `WrappedDEK` object as v1: `suite` = `v2-x25519-mlkem768`, `epk` = the 1120-byte X-Wing ciphertext, `nonce`, `wct`; the bundle signing transcript is unchanged. A bundle may mix v1 and v2 entries (one per member, by the member's key type); a v2 entry opens only with the member's hybrid key and a v1 entry only with its P-256 key. An envelope labelled v2 uses the v1 payload AEAD; the label is bound in its AAD, so relabelling between suites fails authentication. **Writers.** grant-keyd's write suite (`grant_crypto_suite`) is `v2-x25519-mlkem768` or `v1-ecdh-p256`: a v2 bundle has a v2 entry for every member and the bundle `suite` `v2-x25519-mlkem768`; a v1 bundle has v1 entries and `suite` `v1-ecdh-p256`. A v2 writer never gives one member a v1 entry, since every entry carries the same DEK. A producer labels each envelope with the `suite` of the bundle its DEK came from. Readers accept either label and either bundle suite. **Pinned test vectors:** [`envelope/testdata/xwing-kat.json`](envelope/testdata/xwing-kat.json), the `draft-ietf-hpke-pq` vectors for KEM 0x647a (key expansion and decapsulation), checked by both implementations; the Go key expansion is also checked against Go's `crypto/hpke` MLKEM768X25519. Interop: [`envelope/testdata/v2-fixture.json`](envelope/testdata/v2-fixture.json) (Go writes, Rust opens) and `tests/rustcrypto_wire_interop.sh` (Rust writes a mixed bundle, Go opens). Before this, the Rust code hashed the X-Wing label first (draft revision -04) and had no wire form; no v2 artifact was ever written, so v2 moved to the current construction under the same suite id.

An unknown or absent suite is a hard, fail-closed error (`ErrUnsupportedSuite`) — distinct from a decryption failure, and returned before any key operation, so it leaks nothing about keys.

## Structures (JSON; byte fields are base64-std)

### Envelope — a sealed stream message
```
{ "suite": "v1-ecdh-p256", "rs": "<release-set>", "gen": <uint64>,
  "nonce": <12 bytes>, "ct": <AES-256-GCM ciphertext || 16-byte tag> }
```
`AAD = len8(suite)‖suite ‖ len8(rs)‖rs ‖ be64(gen) ‖ additional`, where `additional` is the data topic (key expression) when the caller binds it, else empty. `len8` is an 8-byte big-endian length prefix; `be64` is 8-byte big-endian. Length-prefixing makes the concatenation unambiguous.

### WrappedDEK — the DEK sealed to one member
```
{ "suite": "v1-ecdh-p256", "epk": <ephemeral public point, uncompressed>,
  "nonce": <12 bytes>, "wct": <AES-256-GCM(KEK) of the 32-byte DEK || tag> }
```
`KEK = HKDF-SHA256(secret = ECDH(eph, recipient), salt = "", info = "grant-crypto/dek-wrap/v1", L = 32)`.
`AAD = len8(suite)‖suite ‖ epk ‖ recipientPublicPoint` — binding the suite and **both** public keys, so a wrap cannot be re-presented for a different recipient or downgraded.

### KeyBundle — published on `keys/<release-set>/<generation>`
```
{ "suite": "v1-ecdh-p256", "rs": "<release-set>", "gen": <uint64>,
  "members": { "<memberId>": WrappedDEK, ... },
  "signer": "<key-service identity>", "sig": <signature>,
  "signer_svid": "<key-service SVID, PEM>"  // OPTIONAL; NOT in the transcript
}
```
Built fail-closed: any per-member wrap failure aborts the whole bundle (never a partial bundle).

**Authentication (decision §7).** The key-service signs the bundle; a member MUST verify before trusting any wrapped key. For `v1`, the signature is **ECDSA-P256 over SHA-256** of the canonical transcript (a post-quantum suite moves this to ML-DSA):
```
transcript =
  len8("grant-crypto/bundle-sig/v1") ‖ "grant-crypto/bundle-sig/v1" ‖
  len8(suite)‖suite ‖ len8(rs)‖rs ‖ be64(gen) ‖ len8(signer)‖signer ‖
  be64(N) ‖  for each memberId in ascending order:
             len8(id)‖id ‖ len8(wrap.suite)‖wrap.suite ‖
             len8(wrap.epk)‖wrap.epk ‖ len8(wrap.nonce)‖wrap.nonce ‖ len8(wrap.wct)‖wrap.wct
```
`sig` itself is excluded from the transcript it covers. `signer` binds the claimed identity, so a signature cannot be moved to another signer; the verifier maps `signer` to a trusted public key. `signer_svid` (decision §7 rev 2) is an OPTIONAL, **self-describing** carrier of that key: the key-service's own SVID (PEM), so a member validates it against the SPIRE root + expected key-service SPIFFE ID and obtains the verifying key without a side channel — and an old cached bundle stays verifiable after the key-service rotates its identity. It is deliberately **excluded from the transcript**, so its presence or absence never changes `sig` or the conformance vectors; a member MAY instead be handed the verifying key out of band. Verification failure, an absent signature, or the wrong key is `ErrBadSignature` — the member treats the bundle as untrusted and unwraps nothing.

### Member hybrid key package — a member's suite `v2` public key

Status: **built** (Rust core [`sdk/core/src/keypackage.rs`](sdk/core/src/keypackage.rs); verifier in grant-keyd [`keyd/src/hybrid.rs`](keyd/src/hybrid.rs)); the Go reference does not read it yet. A member's certificate (its SVID, or for a member identified by the portal CA its portal leaf) carries its P-256 (`v1`) key; the X-Wing public key does not fit in that certificate, so the member publishes it in this signed record, placed at `<cert_dir>/<member-id>.xwing.json` (a federated member: `<cert_dir>/federated/<trust-domain>/<path>.xwing.json`).
```
{ "v": 1, "suite": "v2-x25519-mlkem768",
  "member": "<full SPIFFE ID, or portal identity URI>", "pk": <1216-byte X-Wing public key>,
  "issued_at": <uint64 Unix seconds>, "not_after": <uint64 Unix seconds>,
  "svid": "<the signing certificate, PEM: SVID leaf, or portal leaf then intermediates>",
  "sig": <ECDSA-P256/SHA-256, DER> }
```
```
transcript =
  len8("grant-crypto/keypackage-sig/v1") ‖ "grant-crypto/keypackage-sig/v1" ‖ be32(v) ‖
  len8(suite)‖suite ‖ len8(member)‖member ‖ len8(pk)‖pk ‖ be64(issued_at) ‖ be64(not_after)
```
`sig` is made with the private key of the certificate in `svid`, which is not in the transcript (it is the key the signature is checked under). Unknown fields are refused. The field keeps the name `svid` for both kinds of member. **Two identity planes.** A member is identified either by SPIRE or by the portal CA, and the verifier decides which on the same rule as for its recipient key (grant-keyd: portal first, when the member's `<member-id>.pem` is a valid portal leaf for it, else SPIRE); a package signed on the other plane is refused. For a SPIRE member, `member` is its SPIFFE ID and `svid` its SVID, validated against the SPIRE trust root. For a portal-CA member, `member` is its identity URI `<portal_uri_prefix><member-id>` and `svid` a portal leaf for it, validated against the portal offline-CA root with the same identity binding as its recipient key: CN (less any `.g<N>` generation suffix) equal to the member id, exactly one URI-SAN under the prefix and equal to `member`, client-auth usage, P-256 key. A verifier accepts the package only when all hold, and otherwise treats the member as having no hybrid key: `member` equals the member's expected identity on its plane; `svid` chains to that plane's root and carries that identity, checked at `issued_at`, and, when the verifier has not accepted this package before, also at receipt, so a past certificate key cannot sign a backdated package (SVIDs live for hours, the package for days); `sig` verifies under the certificate's key; `issued_at` is not more than 300 s in the future; `not_after` has not passed; `not_after − issued_at` is within the verifier's lifetime cap (grant-keyd: 30 days unless configured); and the package is either the one last accepted for that member (same `issued_at` and `pk`) or has a higher `issued_at` than it. The verifier keeps the last accepted `issued_at` and `pk` per member in storage that survives a restart and that whoever writes the packages cannot write (grant-keyd: `member_hybrid_key_state`), so an older package put back is refused. **Rotation:** the member generates a new hybrid key, signs a new package with its current certificate and replaces the file; the verifier must read it while that certificate is still valid, or the member signs again. The old seed stays with the member while any generation wrapped to it is still needed.

## Conformance

An implementation is conformant if, for a fixed suite and fixed key material, it (a) produces envelopes/wraps/bundles another implementation opens, and (b) opens those another implementation produced, with identical accept/reject decisions on the negative cases (wrong key, wrong generation, wrong release-set, wrong topic, tampered bytes, unknown suite, bad signature).

The **canonical decrypt-direction test vectors** live in [`envelope/testdata/vectors/`](envelope/testdata/vectors/) (schema: the [`conformance`](conformance/) package): committed fixed keys + produced artifacts + accept/reject cases. The **consumer order** every implementation must follow is `verify → slot → unwrap → open`:

1. if a trust identity is supplied, verify the bundle signature — reject on failure;
2. find the member's slot — reject if absent (not in the audience);
3. unwrap the DEK with the member key — reject on failure;
4. open the envelope with the case key-expression — reject on failure.

Both implementations validate against these vectors: the Go reference (`go test ./envelope -run Conformance`) and the **Rust production reference** ([`sdk/core/`](sdk/core/), `cargo test`) — the Rust read side is byte-compatible and passes all cases. Regenerate only when the format changes: `go run ./cmd/vectorgen ./envelope/testdata/vectors`.

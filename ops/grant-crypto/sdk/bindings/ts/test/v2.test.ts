/**
 * Suite v2 (v2-x25519-mlkem768, X-Wing): a member given its hybrid key opens its v2
 * slot, against the bundle the Go reference writes.
 */

import { test } from "node:test";
import assert from "node:assert/strict";

import { Identity, KeyStore, StreamKey, UnwrapError, MalformedError } from "../src/index";
import { loadV2Fixture, jsonBytes, b64ToBytes, enc, dec } from "./vectors";

const f = loadV2Fixture();
const seed = b64ToBytes(f.hybrid_seed);
// The hybrid member has no P-256 key of its own in the fixture; the classic scalar
// stands in (a v2 slot never uses it).
const scalar = b64ToBytes(f.classic_p256_scalar);

function identity(member: string, hybrid: boolean): Identity {
  const id = Identity.create(member, scalar);
  if (hybrid) id.setHybrid(seed);
  return id;
}

test("both members of a mixed bundle open both envelopes", () => {
  for (const [member, hybrid] of [
    ["classic", false],
    ["hybrid", true],
  ] as const) {
    const id = identity(member, hybrid);
    const ks = KeyStore.create();
    assert.equal(ks.admit(id, jsonBytes(f.bundle)), true, `${member} admits`);
    for (const env of [f.envelope_v1, f.envelope_v2]) {
      assert.equal(dec.decode(ks.open(f.keyexpr, jsonBytes(env))), f.plaintext);
    }
    ks.close();
    id.close();
  }
});

test("a v2 slot without the hybrid key does not open", () => {
  const id = identity("hybrid", false);
  const ks = KeyStore.create();
  assert.throws(() => ks.admit(id, jsonBytes(f.bundle)), UnwrapError);
  ks.close();
  id.close();
});

test("the hybrid member acquires its stream key and seals; the classic member opens", () => {
  const id = identity("hybrid", true);
  const sk = StreamKey.acquire(jsonBytes([f.bundle]), "fixture-rs", id);
  const env = sk.seal(f.keyexpr, enc.encode("sealed by a hybrid member"));
  sk.close();
  id.close();
  const classic = identity("classic", false);
  const ks = KeyStore.create();
  assert.equal(ks.admit(classic, jsonBytes(f.bundle)), true);
  assert.equal(dec.decode(ks.open(f.keyexpr, env)), "sealed by a hybrid member");
  ks.close();
  classic.close();
});

test("setHybrid checks the seed length", () => {
  const id = identity("hybrid", false);
  assert.throws(() => id.setHybrid(new Uint8Array(31)), MalformedError);
  id.close();
});

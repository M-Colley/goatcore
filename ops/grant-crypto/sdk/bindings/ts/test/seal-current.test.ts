/**
 * The current-generation seal guard through the binding: a held stream key seals while
 * its generation is the newest visible, and refuses with SupersededError, sealing and
 * counting nothing, once a newer generation of its release set is visible or its own
 * generation is not in the view.
 */

import { test } from "node:test";
import assert from "node:assert/strict";

import { Identity, KeyStore, StreamKey, SupersededError, MalformedError, Code } from "../src/index";
import { loadVectors, jsonBytes, hexToBytes, enc, dec } from "./vectors";

const vectors = loadVectors();
const RS = "coalition-air";

type Bundle = { rs: string; gen: number } & Record<string, unknown>;

/**
 * The committed base bundle with its release set and generation replaced. The signature
 * no longer matches, which the guard does not read: it judges by release set and
 * generation only (the C ABI tests use really signed generations with different
 * audiences).
 */
function at(base: Bundle, rs: string, gen: number): Bundle {
  return { ...base, rs, gen };
}

test("sealCurrent refuses a superseded key and counts nothing", () => {
  const art = vectors.artifacts["base"]!;
  const base = art.bundle as Bundle;
  const keyexpr = art.keyexpr;
  const id = Identity.create("member", hexToBytes(vectors.keys["member"]!.priv_scalar_hex!));
  const sk = StreamKey.acquire(jsonBytes([base]), RS, id);
  const ks = KeyStore.create();
  try {
    const envelope = sk.sealCurrent(keyexpr, enc.encode("before"), jsonBytes([base]));
    assert.equal(ks.admit(id, jsonBytes(base)), true);
    assert.equal(dec.decode(ks.open(keyexpr, envelope)), "before");

    const before = sk.remaining();
    const views: Record<string, Uint8Array> = {
      "a newer generation is visible": jsonBytes([base, at(base, RS, base.gen + 1)]),
      "an empty view": jsonBytes([]),
      "only another release set": jsonBytes([at(base, "another-set", base.gen)]),
      "only an older generation": jsonBytes([at(base, RS, base.gen - 1)]),
    };
    for (const [name, view] of Object.entries(views)) {
      assert.throws(
        () => sk.sealCurrent(keyexpr, enc.encode("after"), view),
        (e: unknown) => e instanceof SupersededError && e.code === Code.Superseded,
        name,
      );
    }
    assert.throws(
      () => sk.sealCurrent(keyexpr, enc.encode("after"), enc.encode("{not json")),
      MalformedError,
    );
    assert.equal(sk.remaining(), before, "a refused seal counts nothing");

    // Another release set's newer generation does not supersede this key.
    sk.sealCurrent(
      keyexpr,
      enc.encode("after"),
      jsonBytes([base, at(base, "another-set", base.gen + 5)]),
    );
  } finally {
    ks.close();
    sk.close();
    id.close();
  }
});

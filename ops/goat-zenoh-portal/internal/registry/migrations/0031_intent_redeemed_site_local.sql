-- Schema version 31: the re-enrolment intents this site redeemed (ADR 1319
-- decision 7, docs/design/phoenix-reenrolment-intents.md §5), one row per
-- intent nonce.
--
-- An intent names one owner site and only that site's portal redeems it, so a
-- nonce is spent in one place: the table is site-local (class L of
-- island-mode-write-inventory.md §1), a local table in no replication set
-- (registry.LocalTables). Its primary key on the nonce is what makes an
-- intent single-use: RedeemIntent inserts it in the transaction that checks
-- the slot's generation, and a second redemption fails on the key.
--
-- Additive only: one new table, no existing table or column changes.

CREATE TABLE portal_intent_redeemed (
    nonce          TEXT COLLATE "C" PRIMARY KEY,   -- the intent's nonce, base64url
    intent_sha256  TEXT COLLATE "C" NOT NULL,      -- intent.Digest of the signed intent
    slot_id        TEXT COLLATE "C" NOT NULL,      -- the intent's element (slot anchor)
    generation     BIGINT NOT NULL,                -- the slot generation the intent names
    custodian      TEXT COLLATE "C" NOT NULL,      -- the person whose session redeemed it
    redeemed_at    BIGINT NOT NULL                 -- epoch s
);

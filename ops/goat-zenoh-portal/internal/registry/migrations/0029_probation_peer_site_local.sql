-- Schema version 29: probation entries of kind peer (ADR 1232 stages 4 and 5,
-- docs/design/peer-fault-handling.md stage 4), held at the site that measured
-- them.
--
-- An entry is the record of what one site measured: the reader beside that
-- site's router posts its readings to that site's portal, against that site's
-- clock. So the entries are site-local (class L of
-- island-mode-write-inventory.md §1): both tables are local tables in no
-- replication set (registry.LocalTables). Each site opens, updates, closes and
-- escalates its own; a peer faulty as seen from two sites has one entry at
-- each. An entry carries the common probation fields itself, under an id of
-- its own: the replicated probation table never holds a peer entry, and its
-- kind stays identity.
--
-- Additive only: two new tables, no existing table or column changes.

CREATE TABLE probation_peer (
    id                 TEXT COLLATE "C" PRIMARY KEY,               -- ppr-<hex>
    ref                TEXT COLLATE "C" NOT NULL,                  -- peer/<fault_kind>/<subject>
    label              TEXT COLLATE "C" NOT NULL DEFAULT '',
    reason             TEXT COLLATE "C" NOT NULL DEFAULT '',
    detected_at        BIGINT NOT NULL,                            -- epoch s of the first fault
    held_at            BIGINT NOT NULL,                            -- epoch s the entry opened
    held_by            TEXT COLLATE "C" NOT NULL DEFAULT '',
    cure_by            BIGINT NOT NULL DEFAULT 0,
    disposition        TEXT COLLATE "C" NOT NULL,                  -- probation | cured | closed
    decided_at         BIGINT,
    decided_by         TEXT COLLATE "C" NOT NULL DEFAULT '',
    note               TEXT COLLATE "C" NOT NULL DEFAULT '',
    -- The entry's identity: one entry per (fault_kind, subject) at a site.
    fault_kind         TEXT COLLATE "C" NOT NULL,                  -- clock_ahead
    subject            TEXT COLLATE "C" NOT NULL,                  -- a Zenoh ID, or a peering name
    subject_kind       TEXT COLLATE "C" NOT NULL,                  -- zid | peering
    -- The reading's scope and the router that last measured the fault. Clean
    -- evidence counts only from that router.
    site               TEXT COLLATE "C" NOT NULL DEFAULT '',
    observed_by        TEXT COLLATE "C" NOT NULL DEFAULT '',
    measured_value     DOUBLE PRECISION NOT NULL DEFAULT 0,        -- clock_ahead: offset in seconds
    limit_value        DOUBLE PRECISION NOT NULL DEFAULT 0,        -- clock_ahead: the router's limit in seconds
    first_seen_ms      BIGINT NOT NULL DEFAULT 0,
    last_seen_ms       BIGINT NOT NULL DEFAULT 0,
    last_reading_ms    BIGINT NOT NULL DEFAULT 0,
    clean_since_ms     BIGINT NOT NULL DEFAULT 0,                  -- first clean reading since the last fault; 0 = not clean
    attribution_name   TEXT COLLATE "C" NOT NULL DEFAULT '',
    attribution_owner  TEXT COLLATE "C" NOT NULL DEFAULT '',
    episodes           BIGINT NOT NULL DEFAULT 1,                  -- 1 + the number of reopens
    cure_by_overridden BIGINT NOT NULL DEFAULT 0,                  -- 1 when an operator set cure_by by hand
    escalated_at       BIGINT NOT NULL DEFAULT 0,                  -- epoch s the deadline passed while open; 0 = not escalated
    -- Notice state: none | first_notice_drafted | first_notice_approved |
    -- first_notice_sent | reminder_sent | closing_notice_sent. Nothing in the
    -- portal sends mail; these record what a sender did.
    notice_state       TEXT COLLATE "C" NOT NULL DEFAULT 'none',
    reminders_sent     BIGINT NOT NULL DEFAULT 0,
    notice_draft       TEXT COLLATE "C" NOT NULL DEFAULT '',
    notice_approved_by TEXT COLLATE "C" NOT NULL DEFAULT '',
    notice_approved_at BIGINT NOT NULL DEFAULT 0,
    last_notice_at     BIGINT NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX probation_peer_subject_idx ON probation_peer (fault_kind, subject);

-- The history of each peer entry: every open, reopen, close, escalation,
-- deadline change and notice transition, in order.
CREATE TABLE probation_peer_events (
    id       TEXT COLLATE "C" PRIMARY KEY,                         -- ppe-<hex>
    entry_id TEXT COLLATE "C" NOT NULL REFERENCES probation_peer (id),
    seq      BIGINT NOT NULL,                                      -- 1, 2, ... per entry
    at       BIGINT NOT NULL,                                      -- epoch s
    event    TEXT COLLATE "C" NOT NULL,
    actor    TEXT COLLATE "C" NOT NULL DEFAULT '',
    detail   TEXT COLLATE "C" NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX probation_peer_events_entry_idx ON probation_peer_events (entry_id, seq);

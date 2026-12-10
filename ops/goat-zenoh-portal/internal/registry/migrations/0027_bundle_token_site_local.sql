-- Schema version 27: a bundle's download token stays at the site that minted
-- it (design island-mode-multi-writer.md §3.2: the secret columns move to a
-- local table; inventory P1, P2, P7, P9: the writers, P34: the download).
--
-- The token in a bundle link is what lets a download through
-- (/api/org-bundle/<org>/<token>, LookupBundle). Until now it was a column of the
-- org row (vendors.bundle_token) and of the slot row (slots.bundle_token),
-- both replicated, so every site held every org's download secret. The
-- tarball the link serves is a file at the minting site only. Now:
--   - portal_bundle_tokens holds an org's current token, one row per org, at
--     the site that minted the bundle. It is a local table in no replication
--     set (registry.LocalTables); a delete of the org removes its row here
--     (DeleteVendor), and a row whose org another site deleted is never read,
--     since a lookup goes through the org's id;
--   - the org row keeps the bundle's path and mint time and the slot row its
--     cert and bundle stamps, with the token columns empty. Nothing reads the
--     slot's token: the link is the org's.
-- This version moves the token each org row holds into the table and empties
-- both columns. A site that ran version 26 holds every site's tokens, so it
-- keeps them in its own table until the next mint replaces them; a download
-- still needs the tarball, which only the minting site has.

CREATE TABLE portal_bundle_tokens (
    vendor_id     TEXT COLLATE "C" PRIMARY KEY,
    bundle_token  TEXT COLLATE "C" NOT NULL
);

INSERT INTO portal_bundle_tokens (vendor_id, bundle_token)
SELECT id, bundle_token FROM vendors WHERE coalesce(bundle_token, '') <> '';

UPDATE vendors SET bundle_token = NULL WHERE bundle_token IS NOT NULL;
UPDATE slots SET bundle_token = NULL WHERE bundle_token IS NOT NULL;

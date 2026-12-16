-- A person's last activity at each site, Kratos database
-- (docs/design/phoenix-provenance.md §4, ADR 1089's dormancy signal).
--
-- Kratos sessions stay at the site where the person logged in, so each site
-- records, at most once a day, the date of each person's latest login there.
-- The rows replicate (ory_spock_inclusion_tables); sessions never do. Class 2:
-- each row is written only by the site it names.
--
-- The table alone, in its own file: it is in the seed set of
-- site-seed-from-peer.yml, which installs this file on the peer and at the
-- joiner before the data-only load, and in the ory_narrow repset, which
-- ory-narrow-repset fills after installing it. The record trigger and
-- goat_identity_seen_start() are in hub-authority/kratos.sql. Idempotent.
CREATE TABLE IF NOT EXISTS public.goat_identity_seen (
    identity_id uuid NOT NULL,
    site        text NOT NULL,   -- goat_this_site() of the writing site
    seen_on     date NOT NULL,
    PRIMARY KEY (identity_id, site)
);
ALTER TABLE public.goat_identity_seen OWNER TO CURRENT_USER;
REVOKE ALL ON public.goat_identity_seen FROM PUBLIC;

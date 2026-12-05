-- Three databases consumed by the split Netbird management containers.
-- Spock replicates `netbird` across sites: the tables of the `netbird_mgmt`
-- replication set (ops/ansible/roles/spock-mesh-peering/, ADR 1084).
-- `netbird_idp` has the Spock extension (02-spock-extension.sql) but no Spock
-- node, so it is not replicated. `netbird_events` is per-site by design (audit
-- log; keep local for sovereignty unless centralized audit becomes a
-- requirement).
CREATE DATABASE netbird;
CREATE DATABASE netbird_idp;
CREATE DATABASE netbird_events;
-- Block 21C — Ory IdP logical databases.
-- Kratos and Hydra each get their own database. On a site that sets
-- `ory_spock_enabled`, the tables of the `ory_narrow` replication set replicate
-- between sites and the rest stay per-site; the ory-narrow-repset role installs
-- the Spock extension and the subscriptions (ops/ansible/roles/ory-narrow-repset/,
-- ADR 1010 D8). pg_trgm and btree_gin contribs (required by Kratos's
-- identity-search-index migration) are installed in 02-spock-extension.sql.
CREATE DATABASE kratos;
CREATE DATABASE hydra;
-- ADR 1165 step A — the id console's onboarding store and org registry, one
-- database per store. Created here so a new host has them; owned by postgres
-- until the id-admin-console role (tasks/postgres-db.yml) creates the
-- `id_console` login role and hands both to it, which it also does on existing
-- hosts. Per-site: no spock extension, no replication set (island-mode program
-- step 6 is where they would join one).
CREATE DATABASE id_console_onboard;
CREATE DATABASE id_console_orgs;
-- ADR 1165 step A — the goat-zenoh-portal registry. Created here so a new host
-- has it; owned by postgres until the goat-zenoh-portal-store role
-- (tasks/schema.yml) hands it to the role that owns the registry schema, which
-- cannot log in, and installs the schema. Per-site: no spock extension, no
-- replication set (island-mode program step 6 is where it would join one).
CREATE DATABASE portal_registry;
-- ADR 1296 D1 — goat's admin stores (the three above) in one database, one
-- schema each, where admin_stores_shared_database is true. Made here so a new
-- host has it, the bootstrap role's, closed to PUBLIC; the store roles
-- (goat-zenoh-portal-store, id-admin-console-store) make each schema in it
-- and let each login connect, and make it on an existing host. Unused while
-- the flag is false. Per-site: no spock extension, no replication set (ADR
-- 1296 rollout step 5 is where it would join one).
CREATE DATABASE goat_admin TEMPLATE template0;
REVOKE ALL ON DATABASE goat_admin FROM PUBLIC;
\connect goat_admin
REVOKE ALL ON SCHEMA public FROM PUBLIC;
\connect postgres

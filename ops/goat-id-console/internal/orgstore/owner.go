package orgstore

import (
	"database/sql"
	"fmt"
	"log/slog"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// Owner site (ADR 1165; docs/design/island-mode-multi-writer.md §3.1, class 2;
// write inventory C32).
//
// With a site configured (WithSite), a new org is owned by the site that
// registered it, and UpdateOrg, the one write that edits an org's facts in
// place, is made only at the owner site. An org with an empty owner_site,
// registered before the site was configured, is the hub's, and stays so:
// nothing fills the column in later (a whole-row rewrite at the hub could
// replace, on heal, a change another site made to the org while cut off).
//
// Nothing else in the registry is owner-filtered, by its class in
// docs/design/island-mode-write-inventory.md: registering an org and adding an
// alias are unique by value and accepted at any site (C31, C34); a parent edge
// is a row of its own (C33); merge and unmerge rewrite many rows and have
// their own rule (C35); a negative pair is a new row (C36).
//
// Single-site: no statement names the column and the schema stays at version 1.

// ownerSiteSQL is migration version 2. Additive, and empty on every existing
// row.
const ownerSiteSQL = `
ALTER TABLE orgs ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
`

// OwnedTables are the tables that carry owner_site.
var OwnedTables = []string{"orgs"}

// Site returns the site identity the store was opened with.
func (s *Store) Site() siteid.Identity { return s.site }

// logOwnerSiteMigration states, once per Open, what happened to schema version
// 2: before is the database's version before this Open ran its migrations.
func logOwnerSiteMigration(before int, site siteid.Identity) {
	switch {
	case site.SingleSite() && before < 2:
		slog.Info("org registry: schema versions 2 to 5 (owner_site, value_collisions, parent cycles, merge check) not applied: no site is set (GOAT_SITE), so the store stays at version 1, the version store-migrate export copies back to SQLite")
	case site.SingleSite():
		slog.Info(fmt.Sprintf("org registry: the schema is at version %d and no site is set (GOAT_SITE): the owner_site column stays in place and is not read", before))
	case before < 2:
		slog.Info("org registry: applied schema versions 2 to 5 (owner_site, value_collisions, parent cycles, merge check): this console has a site, so an org carries the site that owns it",
			slog.String("site", site.Site), slog.String("hub", site.Hub))
	case before < 3:
		slog.Info("org registry: applied schema versions 3 to 5 (value_collisions, parent cycles, merge check)",
			slog.String("site", site.Site), slog.String("hub", site.Hub))
	case before < 4:
		slog.Info("org registry: applied schema versions 4 and 5 (parent cycles, merge check)",
			slog.String("site", site.Site), slog.String("hub", site.Hub))
	case before < 5:
		slog.Info("org registry: applied schema version 5 (merge check)",
			slog.String("site", site.Site), slog.String("hub", site.Hub))
	}
}

// owns reports whether this site may edit an org whose owner_site is owner.
// Single-site owns every org; the hub also owns orgs with no owner.
func (s *Store) owns(owner string) bool {
	if s.site.SingleSite() {
		return true
	}
	return owner == s.site.Site || (owner == "" && s.site.IsHub())
}

// Owns is owns for callers that refuse a write before its side effects start.
func (s *Store) Owns(owner string) bool { return s.owns(owner) }

// ownerFilter returns the SQL that restricts a statement on orgs to rows this
// site owns, as " AND ...", with its argument appended to args. Single-site
// it returns "" and args unchanged.
func (s *Store) ownerFilter(args []any) (string, []any) {
	if s.site.SingleSite() {
		return "", args
	}
	args = append(args, s.site.Site)
	if s.site.IsHub() {
		return fmt.Sprintf(" AND (owner_site = $%d OR owner_site = '')", len(args)), args
	}
	return fmt.Sprintf(" AND owner_site = $%d", len(args)), args
}

// ownedWriteLanded returns ErrNotOwnerSite when an owner-filtered UPDATE of
// one org matched no row because another site owns it. Single-site, and for
// any other outcome, it returns nil.
func (s *Store) ownedWriteLanded(id string, res sql.Result) error {
	if s.site.SingleSite() {
		return nil
	}
	if n, err := res.RowsAffected(); err != nil || n != 0 {
		return nil //nolint:nilerr // an unknown row count is treated as written, as before
	}
	var owner string
	err := s.db.Get(&owner, `SELECT owner_site FROM orgs WHERE id = $1`, id)
	if err != nil {
		return nil //nolint:nilerr // the org is gone: the caller's read-back reports that
	}
	if !s.owns(owner) {
		return fmt.Errorf("%w: %s is owned by %s", ErrNotOwnerSite, id, ownerLabel(owner))
	}
	return nil
}

func ownerLabel(owner string) string {
	if owner == "" {
		return "the hub (no owner recorded yet)"
	}
	return owner
}

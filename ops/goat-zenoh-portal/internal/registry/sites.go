package registry

// Island mode (ADR 1165 step B): the site this portal runs at, the slot
// ranges each site owns, and the errors a write made at the wrong site or a
// second time returns. Design: docs/design/island-mode-multi-writer.md §3.

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"log/slog"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// The SQLSTATEs the schema's functions raise (migrations/0002_multi_writer.sql).
const (
	sqlstateNotOwnerSite = "GP001"
	sqlstateAlreadyDone  = "GP002"
	sqlstateStale        = "GP003"
	sqlstateRestamped    = "GP004"
	sqlstateNoData       = "P0002"
	sqlstateCardinality  = "21000" // portal_org_id_held: more than one org holds the prefix
)

// ErrNotOwnerSite is a write refused because another site owns the record.
// The wrapped message names the owning site and this site; the change is
// made at the owning site.
var ErrNotOwnerSite = errors.New("another site owns this record")

// ErrAlreadyDone is a one-time action (a decision on a request, a credential
// collection) that was already taken.
var ErrAlreadyDone = errors.New("already done once")

type siteError struct {
	sentinel error
	msg      string
}

func (e siteError) Error() string        { return e.msg }
func (e siteError) Unwrap() error        { return e.sentinel }
func (e siteError) Is(target error) bool { return target == e.sentinel }

// mapSiteError turns the schema functions' SQLSTATEs into the registry's
// errors: GP001 is ErrNotOwnerSite, GP002 ErrAlreadyDone, GP003
// ErrStaleGeneration, GP004 ErrSlotRestamped, P0002 ErrNotFound.
// Any other error is returned unchanged.
func mapSiteError(err error) error {
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) {
		return err
	}
	msg := pgErr.Message
	if pgErr.Hint != "" {
		msg += "; " + pgErr.Hint
	}
	switch pgErr.Code {
	case sqlstateNotOwnerSite:
		return siteError{sentinel: ErrNotOwnerSite, msg: msg}
	case sqlstateAlreadyDone:
		return siteError{sentinel: ErrAlreadyDone, msg: msg}
	case sqlstateStale:
		return siteError{sentinel: ErrStaleGeneration, msg: msg}
	case sqlstateRestamped:
		return siteError{sentinel: ErrSlotRestamped, msg: msg}
	case sqlstateNoData:
		return siteError{sentinel: ErrNotFound, msg: msg}
	case sqlstateCardinality:
		return siteError{sentinel: ErrOrgPrefixQueued, msg: msg}
	}
	return err
}

// ErrSiteNameCleared refuses a start with no site name at a registry that
// records one: every owner check would pass, at every site.
var ErrSiteNameCleared = errors.New("this registry records a site name and none was given")

// ErrSiteNotInstalled refuses a start whose GOAT_SITE is not the name the
// installer records at this site (goat_installer.site, schema version 13), or
// where the installer records the goatnet's hub but no name for this site.
var ErrSiteNotInstalled = errors.New("GOAT_SITE is not the site name the installer records in this database")

// SetSite records the name of the site this portal runs at (design §9.1 P5),
// read from GOAT_SITE at start. The name is local to this site's database.
// An empty name is a portal at one site only: every owner check passes. A
// name once recorded is never cleared: an empty name at such a registry is
// ErrSiteNameCleared. Where the installer records this site's name, a
// different name is ErrSiteNotInstalled; so is any name where the installer
// records the hub but no site name.
func (r *Registry) SetSite(ctx context.Context, site string) error {
	site = strings.TrimSpace(site)
	var rec struct {
		Installed sql.NullString `db:"installed"`
		Only      bool           `db:"only"`
		Hub       bool           `db:"hub"`
	}
	if err := r.db.GetContext(ctx, &rec, `SELECT portal_installer_site() AS installed, portal_site_from_installer_only() AS only, portal_hub_site() IS NOT NULL AS hub`); err != nil {
		return fmt.Errorf("read the installer's site name: %w", err)
	}
	switch {
	case rec.Installed.Valid && rec.Installed.String != site:
		return fmt.Errorf("%w: GOAT_SITE=%q, the installer records %q; set GOAT_SITE=%s, or run the goat-zenoh-portal-store role with goatnet_site set to this site's name",
			ErrSiteNotInstalled, site, rec.Installed.String, rec.Installed.String)
	case !rec.Installed.Valid && rec.Only:
		return fmt.Errorf("%w: the installer records the goatnet's hub here but no name for this site; run the goat-zenoh-portal-store role with goatnet_site set to this site's name",
			ErrSiteNotInstalled)
	case rec.Hub && !rec.Only:
		// The installer's record of the hub, without the installer's site
		// reader: a record from before registry version 13, or a reader
		// the installer did not make.
		return fmt.Errorf("%w: the installer records the goatnet's hub here but not this site's name in registry version 13's form; run the goat-zenoh-portal-store role with goatnet_site set to this site's name",
			ErrSiteNotInstalled)
	}
	if site == "" {
		cur, err := r.Site(ctx)
		if err != nil {
			return fmt.Errorf("read site name: %w", err)
		}
		if cur != "" {
			return fmt.Errorf("%w: it is %q; set GOAT_SITE=%s and GOAT_HUB_SITE again", ErrSiteNameCleared, cur, cur)
		}
	}
	_, err := r.db.ExecContext(ctx,
		`INSERT INTO portal_site (singleton, site, set_at) VALUES (true, $1, $2)
		 ON CONFLICT (singleton) DO UPDATE SET site = EXCLUDED.site, set_at = EXCLUDED.set_at
		 WHERE portal_site.site IS DISTINCT FROM EXCLUDED.site`,
		site, time.Now().Unix())
	if err != nil {
		return fmt.Errorf("record site name: %w", err)
	}
	return nil
}

// ErrHubDisagrees is a portal whose GOAT_HUB_SITE names a hub that has
// recorded a different hub (portal_hub_views).
var ErrHubDisagrees = errors.New("the site named as hub records a different hub")

// SetHub records the goatnet's hub (GOAT_HUB_SITE): the site that owns a
// record no site owns. Call it after SetSite. Locally, and, at a portal with
// a site name, in this site's row of portal_hub_views, which every site
// sees. It refuses (ErrHubDisagrees) when the site named as hub has recorded
// a different hub: that site was given another hub, or has moved to one
// this site was not given. Other disagreements are not refused at start
// (a hub move restarts the sites one by one); while any remain, no site
// changes a record that has no owner.
func (r *Registry) SetHub(ctx context.Context, hub string) error {
	hub = strings.TrimSpace(hub)
	if _, err := r.db.ExecContext(ctx,
		`INSERT INTO portal_site (singleton, hub) VALUES (true, $1)
		 ON CONFLICT (singleton) DO UPDATE SET hub = EXCLUDED.hub`, hub); err != nil {
		return fmt.Errorf("record hub: %w", err)
	}
	site, err := r.Site(ctx)
	if err != nil {
		return fmt.Errorf("record hub: read site name: %w", err)
	}
	if site == "" {
		return nil
	}
	if _, err := r.db.ExecContext(ctx,
		`INSERT INTO portal_hub_views (site, hub, set_at) VALUES ($1, $2, $3)
		 ON CONFLICT (site) DO UPDATE SET hub = EXCLUDED.hub, set_at = EXCLUDED.set_at
		 WHERE portal_hub_views.hub IS DISTINCT FROM EXCLUDED.hub`,
		site, hub, time.Now().Unix()); err != nil {
		return fmt.Errorf("record hub for site %s: %w", site, mapSiteError(err))
	}
	var named string
	err = r.db.GetContext(ctx, &named, `SELECT hub FROM portal_hub_views WHERE site = $1`, hub)
	if errors.Is(err, sql.ErrNoRows) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("read the hub's recorded hub: %w", err)
	}
	if named != hub {
		return fmt.Errorf("%w: this site (%s) is given hub %s, and %s records hub %s; set one goatnet_hub_site for the goatnet",
			ErrHubDisagrees, site, hub, hub, named)
	}
	return nil
}

// HubViews lists the hub each site recorded, by site.
func (r *Registry) HubViews(ctx context.Context) (map[string]string, error) {
	var rows []struct {
		Site string `db:"site"`
		Hub  string `db:"hub"`
	}
	if err := r.reader().SelectContext(ctx, &rows, `SELECT site, hub FROM portal_hub_views ORDER BY site`); err != nil {
		return nil, err
	}
	out := make(map[string]string, len(rows))
	for _, v := range rows {
		out[v.Site] = v.Hub
	}
	return out, nil
}

// RequireRangesForSite refuses a portal that has a site name and no slot
// ranges: with no ranges every site would claim and collect from the same
// pool while cut off (design §3 class 2).
func RequireRangesForSite(site string, ranges []SlotRange) error {
	if strings.TrimSpace(site) != "" && len(ranges) == 0 {
		return fmt.Errorf("GOAT_SITE is %q and PORTAL_SLOT_RANGES is empty: a portal at one site of several needs "+
			"the goatnet's slot ranges (site:lo-hi,...), the same list at every site; at a goatnet of one site, "+
			"unset GOAT_SITE and GOAT_HUB_SITE to run single-site, or declare its one range", site)
	}
	return nil
}

// Site returns the site name SetSite recorded, or "" for a single-site portal.
func (r *Registry) Site(ctx context.Context) (string, error) {
	var s string
	err := r.reader().GetContext(ctx, &s, `SELECT portal_site()`)
	return s, err
}

// SlotRange is one site's share of the slot pool: idx lo to hi, inclusive.
type SlotRange struct {
	Site string `db:"site" json:"site"`
	Lo   int64  `db:"lo"   json:"lo"`
	Hi   int64  `db:"hi"   json:"hi"`
}

// ParseSlotRanges reads PORTAL_SLOT_RANGES: comma-separated site:lo-hi, for
// example "site_a:0-499,site_b:500-999". Empty is no ranges.
func ParseSlotRanges(s string) ([]SlotRange, error) {
	var out []SlotRange
	for _, part := range strings.Split(s, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		site, span, ok := strings.Cut(part, ":")
		lo, hi, ok2 := strings.Cut(span, "-")
		var r SlotRange
		if ok && ok2 {
			r.Site = strings.TrimSpace(site)
			_, err1 := fmt.Sscanf(strings.TrimSpace(lo), "%d", &r.Lo)
			_, err2 := fmt.Sscanf(strings.TrimSpace(hi), "%d", &r.Hi)
			ok = err1 == nil && err2 == nil && r.Site != "" && r.Lo >= 0 && r.Hi >= r.Lo
		}
		if !ok || !ok2 {
			return nil, fmt.Errorf("slot range %q: want site:lo-hi with 0 <= lo <= hi", part)
		}
		out = append(out, r)
	}
	for i := range out {
		for j := i + 1; j < len(out); j++ {
			if out[i].Lo <= out[j].Hi && out[j].Lo <= out[i].Hi {
				return nil, fmt.Errorf("slot ranges %s:%d-%d and %s:%d-%d overlap",
					out[i].Site, out[i].Lo, out[i].Hi, out[j].Site, out[j].Lo, out[j].Hi)
			}
		}
	}
	return out, nil
}

// ErrSlotRangesChanged refuses a start whose declared slot ranges differ
// from the ranges the registry holds.
var ErrSlotRangesChanged = errors.New("the declared slot ranges differ from the ranges this registry holds")

// EnsureSlotRanges writes the declared ranges into a registry that holds
// none, and otherwise checks that the declared list is exactly the list the
// registry holds: every site starts with the same list, so the rows are the
// same everywhere and each slot has one owner. A different list is
// ErrSlotRangesChanged; changing the ranges is a change made at the hub after
// heal (design §3, class 5), never by restarting one site with another list.
// An empty declared list checks nothing. A portal with a site name uses
// ApplySlotRanges, which writes ranges only at the hub.
func (r *Registry) EnsureSlotRanges(ctx context.Context, ranges []SlotRange) error {
	if len(ranges) == 0 {
		return nil
	}
	held, err := r.SlotRanges(ctx)
	if err != nil {
		return fmt.Errorf("read slot ranges: %w", err)
	}
	if len(held) > 0 {
		key := func(rs []SlotRange) string {
			parts := make([]string, 0, len(rs))
			for _, sr := range rs {
				parts = append(parts, fmt.Sprintf("%s:%d-%d", sr.Site, sr.Lo, sr.Hi))
			}
			sort.Strings(parts)
			return strings.Join(parts, ",")
		}
		if have, want := key(held), key(ranges); have != want {
			return fmt.Errorf("%w: the registry holds %s and PORTAL_SLOT_RANGES is %s", ErrSlotRangesChanged, have, want)
		}
		return nil
	}
	for _, sr := range ranges {
		if _, err := r.db.ExecContext(ctx,
			`INSERT INTO slot_ranges (site, lo, hi) VALUES ($1, $2, $3) ON CONFLICT (site, lo) DO NOTHING`,
			sr.Site, sr.Lo, sr.Hi); err != nil {
			return fmt.Errorf("slot range %s:%d-%d: %w", sr.Site, sr.Lo, sr.Hi, err)
		}
	}
	return nil
}

// ErrHubUnset is a portal with a site and a hub whose database names no hub:
// the installer has recorded none (installer/hub.sql).
var ErrHubUnset = errors.New("the database names no hub (the installer has recorded none)")

// ErrHubMismatch is a portal whose GOAT_HUB_SITE is not the hub its database
// names (the installer's record).
var ErrHubMismatch = errors.New("GOAT_HUB_SITE is not the hub the database names")

// ErrSlotRangesOverlap is a range the hub was asked to write that overlaps
// one the registry holds.
var ErrSlotRangesOverlap = errors.New("slot range overlaps one the registry holds")

// AtHub reports whether this registry is at the goatnet's hub, as the store's
// own hub-only checks decide it (portal_at_hub(), schema version 7): a
// registry with no site is at the hub; one with a site is at the hub only when
// the installer's record names this site as the hub and every site records
// that hub. A command that writes for the whole goatnet (inventory class 5)
// asks this before it writes, and nothing the caller passes changes it.
func (r *Registry) AtHub(ctx context.Context) (bool, error) {
	var at bool
	err := r.reader().GetContext(ctx, &at, `SELECT portal_at_hub()`)
	return at, err
}

// HubSite returns the hub the database names (the installer's record,
// installer/hub.sql), or "".
func (r *Registry) HubSite(ctx context.Context) (string, error) {
	var s string
	err := r.reader().GetContext(ctx, &s, `SELECT coalesce(portal_hub_site(), '')`)
	return s, err
}

// RequireHub checks, at start, that the hub this portal was given
// (GOAT_HUB_SITE) is the hub its database names. The registry's own checks
// (slot_ranges written at the hub only) read the installer's record, and
// the owner checks read GOAT_HUB_SITE, so the two must agree. An empty hub is
// a single-site portal and needs no setting.
func (r *Registry) RequireHub(ctx context.Context, hub string) error {
	hub = strings.TrimSpace(hub)
	if hub == "" {
		return nil
	}
	db, err := r.HubSite(ctx)
	if err != nil {
		return fmt.Errorf("read the hub: %w", err)
	}
	if db == "" {
		return fmt.Errorf("%w: GOAT_HUB_SITE is %s; run the goat-zenoh-portal-store role with goatnet_hub_site set, which records the hub in this database", ErrHubUnset, hub)
	}
	if db != hub {
		return fmt.Errorf("%w: GOAT_HUB_SITE is %s and the database records hub %s; set one goatnet_hub_site for the goatnet and run the goat-zenoh-portal-store role", ErrHubMismatch, hub, db)
	}
	return nil
}

func rangeList(rs []SlotRange) string {
	parts := make([]string, 0, len(rs))
	for _, sr := range rs {
		parts = append(parts, fmt.Sprintf("%s:%d-%d", sr.Site, sr.Lo, sr.Hi))
	}
	sort.Strings(parts)
	if len(parts) == 0 {
		return "none"
	}
	return strings.Join(parts, ",")
}

// ApplySlotRanges records this portal's declared ranges at start. Ranges are
// written only at the hub (design island-mode-multi-writer.md §5.2):
//   - a single-site portal (no site) is EnsureSlotRanges;
//   - at the hub (site == hub) every range the registry holds must be
//     declared (ErrSlotRangesChanged otherwise: a range is never removed by a
//     restart), and each declared range not held is written, unless it
//     overlaps one held (ErrSlotRangesOverlap);
//   - at any other site nothing is written: the declared list must be exactly
//     the hub's (ErrSlotRangesChanged names both), and a site whose registry
//     has not received the hub's ranges yet does not start.
//
// The database enforces the same: slot_ranges refuses a local write away from
// the hub (ErrNotOwnerSite) and any overlap.
func (r *Registry) ApplySlotRanges(ctx context.Context, ranges []SlotRange, site, hub string) error {
	site, hub = strings.TrimSpace(site), strings.TrimSpace(hub)
	if site == "" {
		return r.EnsureSlotRanges(ctx, ranges)
	}
	held, err := r.SlotRanges(ctx)
	if err != nil {
		return fmt.Errorf("read slot ranges: %w", err)
	}
	if site != hub {
		if rangeList(held) != rangeList(ranges) {
			why := ""
			if len(held) == 0 {
				why = "; the hub's ranges have not reached this site yet"
			}
			return fmt.Errorf("%w: this site (%s) declares %s, the hub (%s) wrote %s%s; declare the hub's list here",
				ErrSlotRangesChanged, site, rangeList(ranges), hub, rangeList(held), why)
		}
		return nil
	}
	declared := map[SlotRange]bool{}
	for _, c := range ranges {
		declared[c] = true
	}
	for _, h := range held {
		if !declared[h] {
			return fmt.Errorf("%w: the registry holds %s:%d-%d and PORTAL_SLOT_RANGES (%s) leaves it out; a range is never removed by a restart",
				ErrSlotRangesChanged, h.Site, h.Lo, h.Hi, rangeList(ranges))
		}
	}
	for _, c := range ranges {
		for _, h := range held {
			if c != h && c.Lo <= h.Hi && h.Lo <= c.Hi {
				return fmt.Errorf("%w: %s:%d-%d overlaps %s:%d-%d; change PORTAL_SLOT_RANGES at the hub",
					ErrSlotRangesOverlap, c.Site, c.Lo, c.Hi, h.Site, h.Lo, h.Hi)
			}
		}
	}
	for _, sr := range ranges {
		if _, err := r.db.ExecContext(ctx,
			`INSERT INTO slot_ranges (site, lo, hi) VALUES ($1, $2, $3) ON CONFLICT (site, lo) DO NOTHING`,
			sr.Site, sr.Lo, sr.Hi); err != nil {
			var pgErr *pgconn.PgError
			if errors.As(err, &pgErr) && (pgErr.Code == "23P01" || pgErr.Code == "23514") {
				return fmt.Errorf("%w: %s:%d-%d: %s", ErrSlotRangesOverlap, sr.Site, sr.Lo, sr.Hi, pgErr.Message)
			}
			return fmt.Errorf("slot range %s:%d-%d: %w", sr.Site, sr.Lo, sr.Hi, mapSiteError(err))
		}
	}
	return nil
}

// SlotRanges lists the declared ranges.
func (r *Registry) SlotRanges(ctx context.Context) ([]SlotRange, error) {
	out := []SlotRange{}
	err := r.reader().SelectContext(ctx, &out, `SELECT site, lo, hi FROM slot_ranges ORDER BY lo, site`)
	return out, err
}

// RequireSlotOwner returns ErrNotOwnerSite when another site's range holds
// the slot, and ErrNotFound for an unknown slot.
func (r *Registry) RequireSlotOwner(ctx context.Context, slotID string) error {
	_, err := r.db.ExecContext(ctx, `SELECT portal_require_slot_owner($1)`, slotID)
	return mapSiteError(err)
}

// ValueCollision is one entry of the resolution queue (design §4): a value
// two sites created while cut off, or an invariant across rows broken by
// writes at two sites.
type ValueCollision struct {
	Kind         string     `db:"kind"          json:"kind"`
	Table        string     `db:"table_name"    json:"table"`
	Value        string     `db:"value"         json:"value"`
	Detail       string     `db:"detail"        json:"detail"`
	RemoteOrigin string     `db:"remote_origin" json:"remote_origin,omitempty"`
	LoggedAt     *time.Time `db:"logged_at"     json:"logged_at,omitempty"`
}

// ValueCollisions lists the resolution queue as this site sees it.
func (r *Registry) ValueCollisions(ctx context.Context) ([]ValueCollision, error) {
	out := []ValueCollision{}
	err := r.reader().SelectContext(ctx, &out,
		`SELECT kind, table_name, coalesce(value, '') AS value, coalesce(detail, '') AS detail,
		        coalesce(remote_origin, '') AS remote_origin, logged_at
		   FROM value_collisions ORDER BY table_name, value`)
	return out, err
}

// ErrCollectionBusy is a collection that waited its bound for another
// collection of the same slot, or for a free lock connection, and did not get
// it. Nothing was changed; the caller asks again.
var ErrCollectionBusy = errors.New("another collection of this slot is running")

// collectionLockWait bounds the wait for a slot's collection lock.
const collectionLockWait = 30 * time.Second

// collectionLockConns is the size of the collection locks' own pool: at most
// this many collections hold a lock at once at one portal; the next waits up
// to collectionLockWait for one to finish.
const collectionLockConns = 8

// unlockSQL releases a slot's collection lock; a variable so a test can make
// the release fail.
var unlockSQL = `SELECT pg_advisory_unlock(hashtextextended('portal-collect:' || $1, 0))`

func (r *Registry) lockPool() (*sql.DB, error) {
	r.lockOnce.Do(func() {
		if r.dsn == "" {
			r.lockErr = errors.New("this registry was opened without a DSN for its collection locks")
			return
		}
		db, err := sql.Open("pgx", r.dsn)
		if err != nil {
			r.lockErr = err
			return
		}
		db.SetMaxOpenConns(collectionLockConns)
		db.SetMaxIdleConns(2)
		db.SetConnMaxIdleTime(5 * time.Minute)
		r.lockDB = db
	})
	return r.lockDB, r.lockErr
}

// LockSlotCollection holds a lock on one slot's collection until the
// returned function is called: the check that the slot is not collected,
// the key rotation, the mint and the collection stamp run as one step, so two
// requests at one site never both rotate the slot's key. It is a session
// advisory lock held on a connection of the locks' own pool, so it holds
// across processes sharing this registry, and the work under it, which uses
// the registry's main pool, never waits on a connection a lock holds. The
// wait for the lock is bounded: past it the result is ErrCollectionBusy.
func (r *Registry) LockSlotCollection(ctx context.Context, slotID string) (func(), error) {
	pool, err := r.lockPool()
	if err != nil {
		return nil, fmt.Errorf("lock slot collection: %w", err)
	}
	wait := r.lockWait
	if wait <= 0 {
		wait = collectionLockWait
	}
	wctx, cancel := context.WithTimeout(ctx, wait)
	defer cancel()
	busy := func(err error) error {
		if errors.Is(err, context.DeadlineExceeded) && ctx.Err() == nil {
			return fmt.Errorf("%w: slot %s, waited %s", ErrCollectionBusy, slotID, wait)
		}
		return fmt.Errorf("lock slot collection: %w", err)
	}
	conn, err := pool.Conn(wctx)
	if err != nil {
		return nil, busy(err)
	}
	if _, err := conn.ExecContext(wctx, `SELECT pg_advisory_lock(hashtextextended('portal-collect:' || $1, 0))`, slotID); err != nil {
		// The wait may have been cancelled mid-lock: discard the session so a
		// lock granted as the wait ended cannot stay held in the pool.
		discardConn(conn, slotID)
		return nil, busy(err)
	}
	// The unlock runs after the request may be done, so its context keeps the
	// request's values but not its cancellation, with a bound of its own.
	return func() {
		uctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
		defer cancel()
		if _, err := conn.ExecContext(uctx, unlockSQL, slotID); err != nil {
			// The lock may still be held: end the session, which releases it,
			// rather than hand the connection back to the pool.
			slog.Warn("unlock slot collection; ending its session", "slot", slotID, "err", err)
			discardConn(conn, slotID)
			return
		}
		if err := conn.Close(); err != nil {
			slog.Warn("unlock slot collection: close connection", "slot", slotID, "err", err)
		}
	}, nil
}

// discardConn closes conn's session instead of returning it to its pool:
// database/sql drops a connection whose Raw callback reports it bad.
func discardConn(conn *sql.Conn, slotID string) {
	_ = conn.Raw(func(any) error { return driver.ErrBadConn })
	if err := conn.Close(); err != nil && !errors.Is(err, driver.ErrBadConn) && !errors.Is(err, sql.ErrConnDone) {
		slog.Warn("collection lock: close connection", "slot", slotID, "err", err)
	}
}

// ForgetHubView removes another site's row of portal_hub_views. It is
// refused at a site whose configured hub (portal_site.hub) is another site; a
// site configured as its own hub may do it, whether or not the other sites
// agree: the recovery when a retired
// or severed site's last row names a different hub, which leaves every record
// with no owner unwritable at every site.
func (r *Registry) ForgetHubView(ctx context.Context, site string) error {
	site = strings.TrimSpace(site)
	res, err := r.db.ExecContext(ctx,
		`DELETE FROM portal_hub_views WHERE site = $1 AND site <> portal_site()`, site)
	if err != nil {
		return mapSiteError(err)
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return fmt.Errorf("%w: no other site's hub view for %q", ErrNotFound, site)
	}
	return nil
}

// RemoveSlotRange removes one slot range. Only the hub, while every site
// records it, or a portal at one site: the recovery when ranges written at two
// cut-off sites overlap, and the first step of changing the list.
func (r *Registry) RemoveSlotRange(ctx context.Context, sr SlotRange) error {
	var n int
	if err := r.db.GetContext(ctx, &n, `SELECT portal_remove_slot_range($1, $2, $3)`,
		sr.Site, sr.Lo, sr.Hi); err != nil {
		return mapSiteError(err)
	}
	if n == 0 {
		return fmt.Errorf("%w: no slot range %s:%d-%d", ErrNotFound, sr.Site, sr.Lo, sr.Hi)
	}
	return nil
}

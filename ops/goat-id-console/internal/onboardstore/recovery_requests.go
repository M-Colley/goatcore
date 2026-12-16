package onboardstore

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"

	"github.com/jmoiron/sqlx"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/selfcheck"
)

// recoveryRequestsSQL makes the three tables behind a recovery code that needs
// a second person before it is released (ADR 1319 decision 11,
// docs/design/recovery-code-approval.md §3):
//
//   - recovery_mint_requests: one row per request, random id; the requester
//     (address, and identity id when the session has one), the subject (identity id and its address at request time), the reason,
//     whether the subject is privileged, and an expiry;
//   - recovery_mint_approvals: a second person's approval, one row per
//     (request, site);
//   - recovery_mint_request_uses: the requester's release of the code, one row
//     per (request, site), naming the recovery_code_mints row it produced.
//
// All three are insert-only and replicate with the store's other tables.
// Keyed per site, two sites cut off from each other that approve or release
// the same request write two rows that both replicate.
var recoveryRequestsSQL = []string{
	`CREATE TABLE IF NOT EXISTS recovery_mint_requests (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject        TEXT COLLATE "C" NOT NULL,
    subject_email  TEXT COLLATE "C" NOT NULL DEFAULT '',
    idp            TEXT COLLATE "C" NOT NULL DEFAULT '',
    requester      TEXT COLLATE "C" NOT NULL,
    requester_id   TEXT COLLATE "C" NOT NULL DEFAULT '',
    reason         TEXT COLLATE "C" NOT NULL,
    privileged     BOOLEAN NOT NULL,
    requested_at   BIGINT NOT NULL,
    expires_at     BIGINT NOT NULL,
    site           TEXT COLLATE "C" NOT NULL DEFAULT ''
)`,
	// A store made before requester_id existed (main since #3245) gets it
	// here; empty on its rows, which are then neither approved nor released.
	`ALTER TABLE recovery_mint_requests ADD COLUMN IF NOT EXISTS requester_id TEXT COLLATE "C" NOT NULL DEFAULT ''`,
	`CREATE TABLE IF NOT EXISTS recovery_mint_approvals (
    request_id   uuid NOT NULL,
    site         TEXT COLLATE "C" NOT NULL,
    approver     TEXT COLLATE "C" NOT NULL,
    approved_at  BIGINT NOT NULL,
    PRIMARY KEY (request_id, site)
)`,
	`CREATE TABLE IF NOT EXISTS recovery_mint_request_uses (
    request_id  uuid NOT NULL,
    site        TEXT COLLATE "C" NOT NULL,
    used_at     BIGINT NOT NULL,
    PRIMARY KEY (request_id, site)
)`,
}

// RecoveryRequestTables are the three tables, in the order they are made.
var RecoveryRequestTables = []string{"recovery_mint_requests", "recovery_mint_approvals", "recovery_mint_request_uses"}

func recoveryRequestsGuardSQL() []string {
	var out []string
	for _, t := range RecoveryRequestTables {
		out = append(out,
			`CREATE OR REPLACE FUNCTION `+t+`_insert_only() RETURNS trigger
			LANGUAGE plpgsql AS $$
			BEGIN
				RAISE EXCEPTION '`+t+` is insert-only: % refused', TG_OP;
			END $$`,
			`CREATE OR REPLACE TRIGGER `+t+`_insert_only
				BEFORE UPDATE OR DELETE ON `+t+`
				FOR EACH ROW EXECUTE FUNCTION `+t+`_insert_only()`,
			`ALTER TABLE `+t+` ENABLE ALWAYS TRIGGER `+t+`_insert_only`)
	}
	return out
}

// recoveryRequestsLock serializes the tables' making between consoles that
// open the store at once.
const recoveryRequestsLock = 0x676f617472637271 // "goatrcrq"

// openRecoveryRequests makes the three tables and their guards, on every Open.
func openRecoveryRequests(ctx context.Context, db *sqlx.DB) error {
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("recovery requests: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(recoveryRequestsLock)); err != nil {
		return fmt.Errorf("recovery requests: %w", err)
	}
	for _, q := range append(append([]string{}, recoveryRequestsSQL...), recoveryRequestsGuardSQL()...) {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("recovery requests: %w", err)
		}
	}
	return tx.Commit()
}

// RecoveryRequest is one request with what is known of its approval and use
// here. Times are Unix seconds.
type RecoveryRequest struct {
	ID           string `db:"id"`
	Subject      string `db:"subject"`
	SubjectEmail string `db:"subject_email"`
	// IdP is the identity provider (Kratos) the subject was read from; the
	// code is minted there only.
	IdP       string `db:"idp"`
	Requester string `db:"requester"`
	// RequesterID is the requester's identity id. Every request made by this
	// version holds one; a row made before the column existed is empty, and
	// such a request is neither approved nor released.
	RequesterID string `db:"requester_id"`
	Reason      string `db:"reason"`
	Privileged  bool   `db:"privileged"`
	RequestedAt int64  `db:"requested_at"`
	ExpiresAt   int64  `db:"expires_at"`
	Site        string `db:"site"`
	// Approver is the earliest approval's approver, from any site whose row has
	// replicated here; empty when none has.
	Approver string `db:"approver"`
	// UsedHere is whether the request was taken for release at this site: the
	// code was shown, or its mint failed after the use was written.
	UsedHere bool `db:"used_here"`
}

// The refusals of the recovery request store.
var (
	ErrRecoveryRequestNotFound = errors.New("no such recovery request")
	ErrRecoveryRequestExpired  = errors.New("the recovery request has expired: ask again")
	// ErrRecoveryApproverIsParty: the approver is the requester or the subject.
	ErrRecoveryApproverIsParty = errors.New("refused: the second person may be neither the person who asked for the code nor the person it is for")
	// ErrRecoveryApproverUnknown: the approver cannot be told apart from the
	// requester or the subject, so the two-person rule cannot be shown to hold.
	ErrRecoveryApproverUnknown = errors.New("refused: this session cannot be compared with the request's requester and subject")
	ErrRecoveryAlreadyApproved = errors.New("the recovery request is already approved at this site")
	// ErrRecoveryApproverNotAdmin: a routine re-bind is approved by an
	// identity administrator only.
	ErrRecoveryApproverNotAdmin = errors.New("refused: a re-bind code is approved by an identity administrator (IAM-ADMIN or PLATFORM-ADMIN)")
	// ErrRecoveryApproverNotOnList: a privileged subject's code is approved by
	// a person on goatnet_rebuild_approvers only.
	ErrRecoveryApproverNotOnList = errors.New("refused: a code for a privileged person is approved by a person on goatnet_rebuild_approvers")
	// ErrRecoveryApproversUnset: with no approver list configured, no
	// privileged approval is possible.
	ErrRecoveryApproversUnset = errors.New("refused: GOATNET_REBUILD_APPROVERS is not set, so no code for a privileged person can be approved")
	ErrRecoveryNotApproved    = errors.New("the recovery request has no approval yet")
	ErrRecoveryNotRequester   = errors.New("refused: only the person who asked for the code may release it")
	ErrRecoveryAlreadyUsed    = errors.New("the recovery request was already used at this site: ask again")
	// ErrRecoveryRequesterUnknown: the session asking has no identity id, so
	// the two-person rule could not be held against it.
	ErrRecoveryRequesterUnknown = errors.New("refused: this session carries no identity id, so it cannot ask for a recovery code that needs a second person; sign in to the console as yourself")
)

// CreateRecoveryRequest writes a request at this site and returns its id.
func (s *Store) CreateRecoveryRequest(ctx context.Context, r RecoveryRequest) (string, error) {
	if strings.TrimSpace(r.Subject) == "" || strings.TrimSpace(r.Requester) == "" || strings.TrimSpace(r.Reason) == "" || strings.TrimSpace(r.IdP) == "" {
		return "", errors.New("recovery request: subject, identity provider, requester and reason are required")
	}
	if strings.TrimSpace(r.RequesterID) == "" {
		return "", ErrRecoveryRequesterUnknown
	}
	if r.ExpiresAt <= r.RequestedAt {
		return "", errors.New("recovery request: the expiry must be after the request")
	}
	var id string
	err := s.db.GetContext(ctx, &id, `
		INSERT INTO recovery_mint_requests (subject, subject_email, idp, requester, requester_id, reason, privileged, requested_at, expires_at, site)
		VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING id::text`,
		r.Subject, r.SubjectEmail, r.IdP, r.Requester, strings.TrimSpace(r.RequesterID), r.Reason, r.Privileged, r.RequestedAt, r.ExpiresAt, s.site.Site)
	if err != nil {
		return "", fmt.Errorf("recovery request for %s: %w", r.Subject, err)
	}
	return id, nil
}

const recoveryRequestSelect = `
	SELECT q.id::text AS id, q.subject, q.subject_email, q.idp, q.requester, q.requester_id, q.reason, q.privileged,
	       q.requested_at, q.expires_at, q.site,
	       COALESCE((SELECT a.approver FROM recovery_mint_approvals a WHERE a.request_id = q.id
	                  ORDER BY a.approved_at, a.site LIMIT 1), '') AS approver,
	       EXISTS (SELECT 1 FROM recovery_mint_request_uses u WHERE u.request_id = q.id AND u.site = $2) AS used_here
	  FROM recovery_mint_requests q`

func getRecoveryRequest(ctx context.Context, q sqlx.QueryerContext, id, site string) (*RecoveryRequest, error) {
	var r RecoveryRequest
	err := sqlx.GetContext(ctx, q, &r, recoveryRequestSelect+` WHERE q.id::text = $1`, id, site)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrRecoveryRequestNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("recovery request %s: %w", id, err)
	}
	return &r, nil
}

// GetRecoveryRequest reads one request.
func (s *Store) GetRecoveryRequest(ctx context.Context, id string) (*RecoveryRequest, error) {
	return getRecoveryRequest(ctx, s.db, id, s.site.Site)
}

// PendingRecoveryRequests lists the requests not yet expired at now, newest
// first.
func (s *Store) PendingRecoveryRequests(ctx context.Context, now int64) ([]RecoveryRequest, error) {
	var out []RecoveryRequest
	err := s.db.SelectContext(ctx, &out, recoveryRequestSelect+` WHERE q.expires_at > $1 ORDER BY q.requested_at DESC, q.id`, now, s.site.Site)
	if err != nil {
		return nil, fmt.Errorf("pending recovery requests: %w", err)
	}
	return out, nil
}

// RecoveryApprover is who asks to approve a request: every form the session
// is known by (its address, its identity id), its identity id on its own, its groups, and the goatnet's
// rebuild approvers' addresses (GOATNET_REBUILD_APPROVERS), with whether that
// list is configured at all.
type RecoveryApprover struct {
	IDs []string
	// IdentityID is the session's identity id: the stable key the two-person
	// rule is held on, since an address can change.
	IdentityID          string
	Groups              []string
	RebuildApprovers    []string
	RebuildApproversSet bool
}

// recoveryApproverGroups are the identity administrators' groups.
var recoveryApproverGroups = []string{"IAM-ADMIN", "PLATFORM-ADMIN"}

// RecoveryApprovalCheck is the one place that answers whether a person may
// approve a recovery request (docs/design/recovery-code-approval.md §3 step
// 2); the route and the page both call it.
//
//	nil                           may approve
//	ErrRecoveryApproverIsParty    the approver is the requester or the subject
//	ErrRecoveryApproverUnknown    they cannot be told apart, so refuse
//	ErrRecoveryApproverNotAdmin   routine subject, approver holds no admin group
//	ErrRecoveryApproversUnset     privileged subject, no approver list configured
//	ErrRecoveryApproverNotOnList  privileged subject, approver not on the list
func RecoveryApprovalCheck(r *RecoveryRequest, a RecoveryApprover) error {
	approver := trimNonEmpty(append(append([]string{}, a.IDs...), a.IdentityID))
	if len(approver) == 0 {
		return fmt.Errorf("%w: no approver identity was presented", ErrRecoveryApproverUnknown)
	}
	// An address can change, so the rule is held on identity ids: with either
	// side's missing, the approver cannot be shown to be someone else.
	if strings.TrimSpace(a.IdentityID) == "" {
		return fmt.Errorf("%w: the session carries no identity id", ErrRecoveryApproverUnknown)
	}
	if strings.TrimSpace(r.RequesterID) == "" {
		return fmt.Errorf("%w: the request records no requester identity id (made before it was recorded): ask again", ErrRecoveryApproverUnknown)
	}
	// The requester's identity id is a party too: a requester whose address
	// changed is still the requester.
	parties := trimNonEmpty([]string{r.Requester, r.RequesterID, r.SubjectEmail, r.Subject})
	if selfcheck.AnySame(approver, parties) {
		return ErrRecoveryApproverIsParty
	}
	// The requester is known by address, so a session known by no address
	// cannot be shown to be someone else.
	if !comparableIdentities(approver, trimNonEmpty([]string{r.Requester})) {
		return fmt.Errorf("%w: the session is known only by %s", ErrRecoveryApproverUnknown, identityDimension(approver))
	}
	if r.Privileged {
		if !a.RebuildApproversSet {
			return ErrRecoveryApproversUnset
		}
		// Membership grants, so it compares exactly (case-insensitive and
		// nothing more): the selfcheck fold over-matches on purpose, which is
		// right for refusing a party and wrong for admitting an approver.
		if !onApproverList(approver, a.RebuildApprovers) {
			return ErrRecoveryApproverNotOnList
		}
		return nil
	}
	for _, g := range a.Groups {
		for _, want := range recoveryApproverGroups {
			if strings.EqualFold(strings.TrimSpace(g), want) {
				return nil
			}
		}
	}
	return ErrRecoveryApproverNotAdmin
}

// ApproveRecoveryRequest records approver's approval at this site, after
// RecoveryApprovalCheck and the expiry. approver is the name written in the
// record; a says who they are.
func (s *Store) ApproveRecoveryRequest(ctx context.Context, id, approver string, a RecoveryApprover, now int64) error {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("approve recovery request: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	r, err := getRecoveryRequest(ctx, tx, id, s.site.Site)
	if err != nil {
		return err
	}
	if r.ExpiresAt <= now {
		return ErrRecoveryRequestExpired
	}
	a.IDs = append([]string{approver}, a.IDs...)
	if err := RecoveryApprovalCheck(r, a); err != nil {
		return err
	}
	res, err := tx.ExecContext(ctx, `
		INSERT INTO recovery_mint_approvals (request_id, site, approver, approved_at)
		VALUES ($1::uuid, $2, $3, $4) ON CONFLICT DO NOTHING`, r.ID, s.site.Site, approver, now)
	if err != nil {
		return fmt.Errorf("approve recovery request %s: %w", id, err)
	}
	n, err := res.RowsAffected()
	if err != nil {
		return fmt.Errorf("approve recovery request %s: %w", id, err)
	}
	if n == 0 {
		return ErrRecoveryAlreadyApproved
	}
	return tx.Commit()
}

// UseRecoveryRequest takes the request for release at this site: the caller
// is the requester, the request is approved and not expired, and it was not
// used here before. The use is written before the code is minted, so a mint
// that then fails leaves the request used and the requester asks again; a
// code is never released twice from one request at one site. It returns the
// request, whose Approver goes into the mint's record.
func (s *Store) UseRecoveryRequest(ctx context.Context, id string, caller RecoveryRequester, now int64) (*RecoveryRequest, error) {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("use recovery request: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock(hashtext($1))`, "recovery-request:"+id); err != nil {
		return nil, fmt.Errorf("use recovery request: %w", err)
	}
	r, err := getRecoveryRequest(ctx, tx, id, s.site.Site)
	if err != nil {
		return nil, err
	}
	if !IsRecoveryRequester(r, caller) {
		return nil, ErrRecoveryNotRequester
	}
	if r.ExpiresAt <= now {
		return nil, ErrRecoveryRequestExpired
	}
	if r.Approver == "" {
		return nil, ErrRecoveryNotApproved
	}
	if r.UsedHere {
		return nil, ErrRecoveryAlreadyUsed
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO recovery_mint_request_uses (request_id, site, used_at) VALUES ($1::uuid, $2, $3)`,
		r.ID, s.site.Site, now); err != nil {
		return nil, fmt.Errorf("use recovery request %s: %w", id, err)
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("use recovery request %s: %w", id, err)
	}
	r.UsedHere = true
	return r, nil
}

// RecoveryRequester is the session that asks to release a code: its identity
// id and its address.
type RecoveryRequester struct {
	IdentityID string
	Email      string
}

// IsRecoveryRequester reports whether caller is the person who asked for r's
// code; the release and the page both call it. Release admits a person, so it
// compares exactly, never with the selfcheck fold (which treats plus tags and
// confusable spellings as one person, right for refusing a party), and on
// the identity id alone: an address can change and change back. A request
// that records no requester id is released to no one.
func IsRecoveryRequester(r *RecoveryRequest, caller RecoveryRequester) bool {
	want := strings.TrimSpace(r.RequesterID)
	return want != "" && strings.TrimSpace(caller.IdentityID) == want
}

// recoverySubjectLockKey is the advisory-lock key of a subject's
// first-enrolment decision.
func recoverySubjectLockKey(subject string) string { return "recovery-subject:" + subject }

// LockRecoverySubject holds a lock on subject at this site until the
// returned release is called. An administrator's mint decides under it
// whether the subject has an earlier mint (the first-enrolment exception,
// docs/design/recovery-code-approval.md §2) and records its own mint before
// releasing it, so a second mint for the same subject waits, then sees the
// first one's record and becomes a request. Only the subject's owning site
// mints (ADR 1205 D6), so a lock at that site is enough. The lock is a
// transaction's, so it is released when the transaction ends, whatever
// happens to the caller.
func (s *Store) LockRecoverySubject(ctx context.Context, subject string) (release func(), err error) {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("lock recovery subject: %w", err)
	}
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock(hashtext($1))`, recoverySubjectLockKey(subject)); err != nil {
		_ = tx.Rollback()
		return nil, fmt.Errorf("lock recovery subject: %w", err)
	}
	return func() { _ = tx.Rollback() }, nil
}

// onApproverList reports whether any of ids is exactly an address on list:
// both ASCII, equal after ASCII lowercasing and trimming, nothing more. A
// non-ASCII address on either side never matches, because Unicode case
// folding maps characters such as U+017F (long s) and U+212A (Kelvin) onto
// ASCII letters.
func onApproverList(ids, list []string) bool {
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if id == "" || !isASCII(id) {
			continue
		}
		for _, l := range list {
			l = strings.TrimSpace(l)
			// Both are ASCII here, so EqualFold folds ASCII case only.
			if isASCII(l) && strings.EqualFold(id, l) {
				return true
			}
		}
	}
	return false
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}

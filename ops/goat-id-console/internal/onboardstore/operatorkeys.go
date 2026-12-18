package onboardstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/selfcheck"
)

// Operator-key lifecycle. Self-service REQUEST, admin-gated APPROVE, live in
// the portal within one reload interval.
//
// An operator key (`op_…`) is what makes a Portal admin action attributable to
// a named person instead of to one shared credential. Until now, issuing one
// meant editing a gitignored envrc on somebody's laptop and redeploying the
// portal — which meant the path of least resistance was to share a key that
// already worked, defeating the attribution the key exists to provide. The
// friction was not a control; the control is a human approving.
//
// Same two-gate shape as SSH keys, and for the same reason: the console is
// reachable with an ordinary web session, so requesting must never authorize.
//
//	requested -> active -> revoked
//	requested -> rejected
const (
	OperatorKeyRequested = "requested"
	OperatorKeyActive    = "active"
	OperatorKeyRejected  = "rejected"
	OperatorKeyRevoked   = "revoked"
)

// ErrOperatorKeyWrongState signals a transition that does not apply to the
// row's current state — a conflict, not a not-found.
var ErrOperatorKeyWrongState = errors.New("operator key is not in the required state")

// ErrOperatorKeyAlreadyDelivered is returned when the secret has already been
// shown once and is therefore gone. It is a normal outcome, not a fault.
var ErrOperatorKeyAlreadyDelivered = errors.New("operator key was already delivered; revoke and request a new one")

// ErrOperatorKeySelfDecision refuses an approve/reject whose decider is the
// row's own requester (#210). Approval IS the grant — the file lands and the
// portal hot-reloads — so a self-approval is one person minting themselves a
// live credential with no second human. The rule lives here, in the store,
// so the browser door and the API door cannot drift into two different rules.
// Self-REVOKE is deliberately not covered: removing your own live key is
// de-escalation, and slowing that down only hurts credential hygiene.
var ErrOperatorKeySelfDecision = errors.New("operator key requests need a different admin: requester and decider are the same person")

// ErrOperatorKeyUnverifiedDecider refuses a decision that CANNOT BE SHOWN to
// involve two people (#210 follow-up). Absence of a match only proves
// difference when the two identities were comparable to begin with: a decider
// known only by email, judging a row filed only under a handle, produces a
// non-match that means nothing. Refusing there is the same fail-closed stance
// the self-decision rule takes — an unverifiable second person is not a
// second person. The message names the door that always resolves an identity,
// so a blocked admin is redirected rather than dead-ended.
var ErrOperatorKeyUnverifiedDecider = errors.New("operator key decision refused: the decider could not be shown to be a different person")

// ErrOperatorKeyReservedHandle refuses a key for a service label
// (IsReservedOperatorKeyHandle). The portal
// lets a key under "operator", "id-console" or "onboard-api" name another
// person in X-Goat-Operator-Actor, because those labels belong to services
// that authenticate the human themselves (GHSA-q7qx). A person's key filed
// under one would let its holder record actions as anyone. The portal also
// refuses these labels from its key directory; this keeps the console from
// issuing a key the portal will not honour, and from being the way one gets
// there if the portal rule ever regresses.
var ErrOperatorKeyReservedHandle = errors.New("that handle is a reserved service label and cannot hold a person's operator key")

// reservedOperatorKeyHandles are the service labels the portal (actorOf) and
// this console (isServiceSponsorLabel) trust to delegate attribution.
var reservedOperatorKeyHandles = []string{"operator", "id-console", "onboard-api"}

// runnerOperatorKeyHandle is the onboarding runner's key label, and with a
// "-" the prefix of its per-site form (onboard-runner-<site>). The console
// classifies a key under either as a service key (handlers.isServiceKeyHandle):
// no live owner check and no per-person tier ceiling. The runner's key is
// provisioned by its role, never issued here, so no row of operator_keys may
// carry that shape.
const runnerOperatorKeyHandle = "onboard-runner"

// IsReservedOperatorKeyHandle reports whether handle is a label this console
// treats as a service's: a built-in service label, the onboarding runner
// (onboard-runner, onboard-runner-<anything>), or one of the configured
// service handles (ONBOARD_SERVICE_OPERATOR_HANDLES). A person's operator key
// and a person's onboarding record are never filed under one.
//
// Case-insensitive, which is wider than the classifier's exact match on
// purpose: key collection matches handles with EqualFold, the key file name
// is the handle, and a refusal may be wider than the trust decision it
// protects but never narrower.
func IsReservedOperatorKeyHandle(handle string, configured ...string) bool {
	h := strings.TrimSpace(handle)
	if h == "" {
		return false
	}
	for _, r := range reservedOperatorKeyHandles {
		if strings.EqualFold(h, r) {
			return true
		}
	}
	if strings.EqualFold(h, runnerOperatorKeyHandle) ||
		(len(h) > len(runnerOperatorKeyHandle) && strings.EqualFold(h[:len(runnerOperatorKeyHandle)+1], runnerOperatorKeyHandle+"-")) {
		return true
	}
	for _, c := range configured {
		if c = strings.TrimSpace(c); c != "" && strings.EqualFold(h, c) {
			return true
		}
	}
	return false
}

// WithServiceOperatorHandles gives the store the console's configured service
// handles (config.Config.ServiceOperatorHandles), so the refusal in
// RequestOperatorKey and ApproveOperatorKey covers them at every door.
func WithServiceOperatorHandles(handles []string) Option {
	return func(s *Store) { s.serviceOperatorHandles = append([]string(nil), handles...) }
}

// reservedOperatorKeyHandle is IsReservedOperatorKeyHandle with this store's
// configured service handles.
func (s *Store) reservedOperatorKeyHandle(handle string) bool {
	return IsReservedOperatorKeyHandle(handle, s.serviceOperatorHandles...)
}

// ActivePersonOperatorKeyUnder reports whether this console has issued a key
// that is still active under handle, in any env. Every row is a person's key,
// so a true answer for a service-shaped handle means a bearer of that handle
// may be a person.
func (s *Store) ActivePersonOperatorKeyUnder(ctx context.Context, handle string) (bool, error) {
	var id string
	err := s.db.GetContext(ctx, &id, `SELECT id FROM `+s.operatorKeysFrom()+` WHERE handle = $1 AND status = $2
		ORDER BY id LIMIT 1`, strings.TrimSpace(handle), OperatorKeyActive)
	if errors.Is(err, sqlErrNoRows()) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("read operator keys: %w", err)
	}
	return true, nil
}

// ServiceShapedOperatorKeys returns the requested and active rows whose
// handle is a reserved service label, oldest first: keys or requests filed
// before the refusal covered that shape. Each must be revoked or rejected.
func (s *Store) ServiceShapedOperatorKeys(ctx context.Context) ([]*OperatorKey, error) {
	rows, err := s.queryOperatorKeys(ctx, `WHERE status IN ($1, $2) ORDER BY created_at, id`,
		OperatorKeyRequested, OperatorKeyActive)
	if err != nil {
		return nil, err
	}
	var out []*OperatorKey
	for _, r := range rows {
		if s.reservedOperatorKeyHandle(r.Handle) {
			out = append(out, r)
		}
	}
	return out, nil
}

// OperatorKey is one person's request for an attributable portal key.
//
// Secret handling. The key VALUE lives in this row only between approval and
// its single delivery to the requester, after which the column is emptied and
// only the fingerprint remains. The portal never reads this table — it reads
// the key file the console writes — so a row with no Secret is fully
// functional. That the value is short-lived here is deliberate: a console
// database that permanently held live bearer tokens would be a strictly worse
// thing to lose than one that holds fingerprints.
type OperatorKey struct {
	ID          string `db:"id"           json:"id"`
	CreatedAt   int64  `db:"created_at"   json:"created_at"`
	Handle      string `db:"handle"       json:"handle"`
	Email       string `db:"email"        json:"email,omitempty"`
	Env         string `db:"env"          json:"env,omitempty"`
	Reason      string `db:"reason"       json:"reason,omitempty"`
	Status      string `db:"status"       json:"status"`
	Fingerprint string `db:"fingerprint"  json:"fingerprint,omitempty"`
	// Secret is the `op_…` value. Present only between approval and delivery.
	Secret      string `db:"secret"       json:"-"`
	DecidedBy   string `db:"decided_by"   json:"decided_by,omitempty"`
	DecidedAt   int64  `db:"decided_at"   json:"decided_at,omitempty"`
	DeliveredAt int64  `db:"delivered_at" json:"delivered_at,omitempty"`
	RevokedBy   string `db:"revoked_by"   json:"revoked_by,omitempty"`
	RevokedAt   int64  `db:"revoked_at"   json:"revoked_at,omitempty"`
	Note        string `db:"note"         json:"note,omitempty"`
	// RequestedBy is the principal that filed the request (the machine
	// principal's handle, or the browser session's email), kept in
	// operator_key_requesters. The two-person rule refuses it as the decider,
	// so one principal cannot request and approve the same key (GHSA-2w7v).
	// Empty when no filer was recorded (a request filed before this existed,
	// or imported from SQLite): such a pending request cannot be decided.
	RequestedBy string `db:"requested_by" json:"requested_by,omitempty"`
}

type operatorKeyRequesterKey struct{}

// WithOperatorKeyRequester records on ctx the principal filing an operator-key
// request; RequestOperatorKey stores it on the new row as RequestedBy.
func WithOperatorKeyRequester(ctx context.Context, principal string) context.Context {
	return context.WithValue(ctx, operatorKeyRequesterKey{}, strings.TrimSpace(principal))
}

func operatorKeyRequesterFrom(ctx context.Context) string {
	v, _ := ctx.Value(operatorKeyRequesterKey{}).(string)
	return v
}

// Deliverable reports whether the requester can still collect their key.
func (k OperatorKey) Deliverable() bool {
	return k.Status == OperatorKeyActive && k.Secret != "" && k.DeliveredAt == 0
}

// Issued reports whether the console ever issued a key for this row: the
// fingerprint is written at approval and kept through revocation. Only an
// issued row's revoke writes a tombstone (GHSA-2w7v).
func (k OperatorKey) Issued() bool { return k.Fingerprint != "" }

// ErrOperatorKeyBadHandle refuses a request under a handle a revocation
// tombstone cannot name (whitespace, '#' or ':'), GHSA-2w7v.
var ErrOperatorKeyBadHandle = errors.New("operator key handle is not valid")

// ErrOperatorKeyLegacyRequest refuses a decision on a pending request filed
// with no recorded filer (filed before the console recorded it, or imported
// from a SQLite checkpoint): the
// two-person rule cannot show the decider differs from the filer, so the row
// must be withdrawn and requested again (GHSA-2w7v review r3). It wraps
// ErrOperatorKeyUnverifiedDecider, so every door refuses it as unverifiable.
// operatorKeyRequesterDirect is recorded when trusted code files a request
// through the store with no principal on ctx (the doors always set one), so
// such a row is decided under the ordinary rule rather than refused.
const operatorKeyRequesterDirect = "(filed directly through the store)"

var ErrOperatorKeyLegacyRequest = errors.New("this request predates recording who filed it, so the two-person rule cannot be checked: withdraw it (revoke) and request again after the upgrade")

// identityIsEmail says which DIMENSION an identity string lives in. Handles
// are the registry's short names and never contain "@"; emails always do.
// That is the whole of the test — nothing here validates an address, it only
// needs to know which set a value could ever have matched.
func identityIsEmail(v string) bool { return strings.Contains(v, "@") }

// trimNonEmpty drops blank and whitespace-only identity forms.
func trimNonEmpty(ids []string) []string {
	out := make([]string, 0, len(ids))
	for _, id := range ids {
		if v := strings.TrimSpace(id); v != "" {
			out = append(out, v)
		}
	}
	return out
}

// comparableIdentities reports whether two identity sets overlap in at least
// one dimension — that is, whether a non-match between them carries any
// information at all. An email-only set against a handle-only set could not
// have matched however identical the people behind them are, so treating its
// non-match as "two people" is the vacuous check this exists to catch.
func comparableIdentities(a, b []string) bool {
	aEmail, aHandle := false, false
	for _, v := range a {
		if identityIsEmail(v) {
			aEmail = true
		} else {
			aHandle = true
		}
	}
	for _, v := range b {
		if identityIsEmail(v) {
			if aEmail {
				return true
			}
			continue
		}
		if aHandle {
			return true
		}
	}
	return false
}

// identityDimension names a set's dimension for a refusal message somebody
// has to act on: "email", "handle", or both when the set spans them.
func identityDimension(ids []string) string {
	email, handle := false, false
	for _, v := range ids {
		if identityIsEmail(v) {
			email = true
		} else {
			handle = true
		}
	}
	switch {
	case email && handle:
		return "email and handle"
	case email:
		return "email"
	default:
		return "handle"
	}
}

// ownerIdentities is every form of the ROW OWNER's identity the console can
// establish. A row filed through the browser carries handle AND email, but
// `goat admin operator-key request --handle x` records a handle and nothing
// else — and against a decider known only by email such a row produced a
// vacuous non-match, which is precisely how a self-approval could still slip
// through. So when the row records no email, resolve one from the owner's
// onboarding record before comparing. Bounded to email-less rows on purpose:
// a row that already carries an email needs no extra query.
func (s *Store) ownerIdentities(ctx context.Context, row *OperatorKey) []string {
	// The principal that filed the request counts as an owner too: approval
	// needs a principal other than the requester, not only other than the
	// handle the key is for (GHSA-2w7v). trimNonEmpty drops it when unset.
	ids := []string{row.Handle, row.RequestedBy}
	if e := strings.TrimSpace(row.Email); e != "" {
		return trimNonEmpty(append(ids, e))
	}
	if e, err := s.ProposalEmailForHandle(ctx, row.Handle); err == nil && e != "" {
		ids = append(ids, e)
	}
	return trimNonEmpty(ids)
}

// OperatorKeyDecisionCheck is the two-person rule (#210), and the ONE place
// that answers "may this decider decide this row". Approve and reject call it
// before mutating; the queue page calls it to render each row — so what the
// page offers and what the store permits are one answer, not two
// implementations of one intention.
//
// deciderIDs is every form the door knows this session by: the browser's
// oauth2-proxy email plus the handle it resolves to, or the API principal's
// per-handle attribution. There is deliberately no exported "does any
// form match" helper any more — that predicate reads as an answer while
// being only half of one, and reaching for it is exactly how the first cut
// let a self-approval through.
//
// Three outcomes, fail-closed by construction:
//
//	nil                             — a different person, provably
//	ErrOperatorKeySelfDecision      — the decider IS the owner
//	ErrOperatorKeyUnverifiedDecider — they cannot be told apart, so refuse
func (s *Store) OperatorKeyDecisionCheck(ctx context.Context, row *OperatorKey, deciderIDs []string) error {
	if row.Status == OperatorKeyRequested && strings.TrimSpace(row.RequestedBy) == "" {
		return fmt.Errorf("%w: %w", ErrOperatorKeyUnverifiedDecider, ErrOperatorKeyLegacyRequest)
	}
	decider := trimNonEmpty(deciderIDs)
	if len(decider) == 0 {
		return fmt.Errorf("%w: no decider identity was presented", ErrOperatorKeyUnverifiedDecider)
	}
	owner := s.ownerIdentities(ctx, row)
	if len(owner) == 0 {
		return fmt.Errorf("%w: this request records no owner identity to compare against", ErrOperatorKeyUnverifiedDecider)
	}
	// Same person under a second spelling counts: case, a plus-address tag
	// and lookalike characters are folded (selfcheck), not only compared
	// with EqualFold.
	for _, d := range decider {
		for _, o := range owner {
			if strings.EqualFold(d, o) || selfcheck.Same(d, o) {
				return ErrOperatorKeySelfDecision
			}
		}
	}
	if !comparableIdentities(decider, owner) {
		return fmt.Errorf("%w: this session is known only by %s and the request only by %s, so the two cannot be compared",
			ErrOperatorKeyUnverifiedDecider, identityDimension(decider), identityDimension(owner))
	}
	return nil
}

// mintOperatorSecret returns a new `op_` key. 32 hex characters of crypto/rand
// — the same shape the hand-issued keys used (`openssl rand -hex 16`), so
// nothing downstream has to learn a new format for keys that are now minted
// rather than typed.
func mintOperatorSecret() (string, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("mint operator key: %w", err)
	}
	return "op_" + hex.EncodeToString(b), nil
}

// OperatorKeyFingerprint is what surfaces and audit records refer to. It is a
// hash prefix rather than the key: a fingerprint identifies a credential in a
// log without being one.
func OperatorKeyFingerprint(secret string) string {
	sum := sha256.Sum256([]byte(secret))
	return "sha256:" + hex.EncodeToString(sum[:])[:16]
}

// newOperatorKeyID mirrors newSSHKeyID: a short random id with a prefix that
// names the thing, so an id in a log or a URL is self-describing.
func newOperatorKeyID() (string, error) {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return "opk-" + hex.EncodeToString(b[:]), nil
}

// RequestOperatorKey records a request. It mints nothing: a request that
// already carried a secret would make "requested" indistinguishable from
// "granted" for anyone who got hold of the row.
//
// Re-requesting while one is already pending or active returns the existing row
// rather than stacking duplicates — two live keys for one person is two things
// to revoke and one of them will be missed.
func (s *Store) RequestOperatorKey(ctx context.Context, k *OperatorKey) (*OperatorKey, error) {
	handle := strings.TrimSpace(k.Handle)
	if handle == "" {
		return nil, fmt.Errorf("operator key request needs a handle")
	}
	if s.reservedOperatorKeyHandle(handle) {
		return nil, fmt.Errorf("%w: %q", ErrOperatorKeyReservedHandle, handle)
	}
	if existing, err := s.LiveOperatorKeyFor(ctx, handle, k.Env); err != nil {
		return nil, err
	} else if existing != nil {
		return existing, nil
	}
	// GHSA-2w7v: the handle must be one a revocation tombstone can name, or the
	// key could be issued and never fully revoked.
	if strings.HasPrefix(handle, ".") || strings.ContainsAny(handle, " \t\r\n#:/\\") || strings.Contains(handle, "..") { // same rule as opkeys.CheckHandle
		return nil, fmt.Errorf("%w: %q starts with '.' or has whitespace, '#', ':', '/', '\\' or '..'", ErrOperatorKeyBadHandle, handle)
	}
	id, err := newOperatorKeyID()
	if err != nil {
		return nil, err
	}
	now := time.Now().Unix()
	row := &OperatorKey{
		ID:        id,
		CreatedAt: now,
		Handle:    handle,
		Email:     strings.TrimSpace(k.Email),
		Env:       strings.TrimSpace(k.Env),
		Reason:    strings.TrimSpace(k.Reason),
		Status:    OperatorKeyRequested,
	}
	row.RequestedBy = operatorKeyRequesterFrom(ctx)
	if row.RequestedBy == "" {
		row.RequestedBy = operatorKeyRequesterDirect
	}
	// The filer row and the key row commit together, filer first: a key row
	// without a filer is refused, never decided under a weaker rule, and a
	// refused key row leaves no filer behind.
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("begin operator key request: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	// One live key per person and goatnet is a check under a lock on the
	// pair, not a unique index: a store opened with a site has no index
	// (migration version 4), so two sites cut off from each other each take
	// a request, both rows replicate, and value_collisions lists the pair for
	// the operator. At one site the lock makes the check and the insert one
	// step, as the index did.
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock(hashtextextended('operator_keys live' || chr(10) || $1 || chr(10) || $2, 0))`,
		row.Handle, row.Env); err != nil {
		return nil, fmt.Errorf("lock operator key request: %w", err)
	}
	var liveID string
	err = tx.GetContext(ctx, &liveID, `SELECT id FROM `+s.operatorKeysFrom()+` WHERE handle = $1 AND env = $2 AND status IN ($3, $4)
		ORDER BY created_at DESC, id LIMIT 1`, row.Handle, row.Env, OperatorKeyRequested, OperatorKeyActive)
	switch {
	case err == nil:
		_ = tx.Rollback()
		return s.OperatorKey(ctx, liveID)
	case !errors.Is(err, sqlErrNoRows()):
		return nil, fmt.Errorf("read live operator key: %w", err)
	}
	if _, err := tx.ExecContext(ctx, `INSERT INTO operator_key_requesters (id, requested_by) VALUES ($1, $2)`,
		row.ID, row.RequestedBy); err != nil {
		return nil, fmt.Errorf("record operator key requester: %w", err)
	}
	// With a site configured the new row is owned by this site (owner.go).
	col, ph, args := s.ownerInsert([]any{row.ID, row.CreatedAt, row.Handle, row.Email, row.Env, row.Reason, row.Status})
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO operator_keys (id, created_at, handle, email, env, reason, status`+col+`)
		VALUES ($1, $2, $3, $4, $5, $6, $7`+ph+`)`,
		args...); err != nil {
		return nil, fmt.Errorf("insert operator key: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("commit operator key request: %w", err)
	}
	return row, nil
}

// ApproveOperatorKey mints the secret and marks the row active. The caller is
// responsible for writing the key file the portal reads — approval that did not
// reach the portal would leave a person holding a credential the fabric refuses,
// which reads to them as "the system is broken".
//
// deciderIDs are every identity form the door knows for the decider, on top
// of decidedBy itself; OperatorKeyDecisionCheck refuses both a decider who IS
// the owner and one who cannot be told apart from them (#210).
//
// State is checked FIRST. A row that is already decided cannot be decided
// again by anybody, so answering "that is your own request" to an owner
// re-clicking a stale Approve button would name the wrong reason — the two-
// person rule is about who may decide, not about a decision already made.
// operatorKeyRevokeAfterRead, when set (tests only), runs between a revoke's
// read of the key and its write.
var operatorKeyRevokeAfterRead func(id string)

// operatorKeyBeforeDecisionWrite, when set (tests only), runs between a
// decision's read of the key and its write.
var operatorKeyBeforeDecisionWrite func(id string)

func (s *Store) ApproveOperatorKey(ctx context.Context, id, decidedBy string, deciderIDs []string) (*OperatorKey, error) {
	row, err := s.OperatorKey(ctx, id)
	if err != nil {
		return nil, err
	}
	if row.Status != OperatorKeyRequested {
		return nil, fmt.Errorf("%w: %s", ErrOperatorKeyWrongState, row.Status)
	}
	// A row filed before RequestOperatorKey refused service labels must not
	// be approvable either.
	if s.reservedOperatorKeyHandle(row.Handle) {
		return nil, fmt.Errorf("%w: %q", ErrOperatorKeyReservedHandle, row.Handle)
	}
	if err := s.OperatorKeyDecisionCheck(ctx, row, append([]string{decidedBy}, deciderIDs...)); err != nil {
		return nil, err
	}
	// With a site configured only the owner site decides (owner.go). Checked
	// after the decision check, so a refused self-decision is refused as such
	// at every site, and before anything is minted; the UPDATE's own filter
	// checks again.
	if err := s.requireOwner(ctx, "operator_keys", id); err != nil {
		return nil, err
	}
	// Two requests for one person and goatnet can both exist after two sites
	// each took one while cut off (value_collisions lists the pair). Only one
	// of them may become a key; the UPDATE below checks again.
	if other, err := s.activeOperatorKeyBeside(ctx, row); err != nil {
		return nil, err
	} else if other != "" {
		return nil, fmt.Errorf("%w: %s already holds active key %s on %q; revoke it or reject this request",
			ErrOperatorKeyWrongState, row.Handle, other, row.Env)
	}
	secret, err := mintOperatorSecret()
	if err != nil {
		return nil, err
	}
	now := time.Now().Unix()
	if operatorKeyBeforeDecisionWrite != nil {
		operatorKeyBeforeDecisionWrite(id)
	}
	// Only while the key is still requested, and with a site configured only
	// at its owner site: a revoke or another decision made since the read
	// above is kept, and reported as the state found.
	// With a ledger (ledger.go) a key revoked there is not approved, and
	// another key counts as active only if the ledger has not revoked it.
	// With operator_key_secrets (version 9) the replicated row's secret stays
	// empty and the secret waits at this site, written in the same
	// transaction as the decision (operatorkey_secret.go).
	rowSecret := secret
	if s.localSecrets {
		rowSecret = ""
	}
	owned, args := s.ownerFilter("owner_site", []any{OperatorKeyActive, rowSecret, OperatorKeyFingerprint(secret), decidedBy, now, id, OperatorKeyRequested})
	notRevoked := ""
	if s.hasLedger() {
		notRevoked = ` AND NOT goat_revoked('console.operator_key', operator_keys.id)`
	}
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("approve operator key: begin: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	res, err := tx.ExecContext(ctx, `
		UPDATE operator_keys
		   SET status = $1, secret = $2, fingerprint = $3, decided_by = $4, decided_at = $5
		 WHERE id = $6 AND status = $7
		   AND NOT EXISTS (SELECT 1 FROM `+s.operatorKeysView()+` o
		                    WHERE o.handle = operator_keys.handle AND o.env = operator_keys.env
		                      AND o.status = $1 AND o.id <> operator_keys.id)`+notRevoked+owned,
		args...)
	if err != nil {
		return nil, fmt.Errorf("approve operator key: %w", err)
	}
	if err := s.ownedWriteLanded(ctx, "operator_keys", id, res); err != nil {
		return nil, err
	}
	if err := s.operatorKeyDecisionLanded(ctx, id, res); err != nil {
		return nil, err
	}
	if s.localSecrets {
		if err := holdOperatorKeySecret(ctx, tx, id, secret); err != nil {
			return nil, err
		}
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("approve operator key: commit: %w", err)
	}
	return s.OperatorKey(ctx, id)
}

// RejectOperatorKey closes a request without minting anything. Same
// requester ≠ decider rule as approve: a self-reject is harmless today, but
// one rule for "decide" is one rule to test and one message to learn.
func (s *Store) RejectOperatorKey(ctx context.Context, id, decidedBy, note string, deciderIDs []string) (*OperatorKey, error) {
	row, err := s.OperatorKey(ctx, id)
	if err != nil {
		return nil, err
	}
	if row.Status != OperatorKeyRequested {
		return nil, fmt.Errorf("%w: %s", ErrOperatorKeyWrongState, row.Status)
	}
	if err := s.OperatorKeyDecisionCheck(ctx, row, append([]string{decidedBy}, deciderIDs...)); err != nil {
		return nil, err
	}
	// With a site configured only the owner site decides (owner.go), after
	// the decision check.
	if err := s.requireOwner(ctx, "operator_keys", id); err != nil {
		return nil, err
	}
	if operatorKeyBeforeDecisionWrite != nil {
		operatorKeyBeforeDecisionWrite(id)
	}
	owned, args := s.ownerFilter("owner_site", []any{OperatorKeyRejected, decidedBy, time.Now().Unix(), strings.TrimSpace(note), id, OperatorKeyRequested})
	res, err := s.db.ExecContext(ctx, `
		UPDATE operator_keys SET status = $1, decided_by = $2, decided_at = $3, note = $4 WHERE id = $5 AND status = $6`+owned,
		args...)
	if err != nil {
		return nil, fmt.Errorf("reject operator key: %w", err)
	}
	if err := s.ownedWriteLanded(ctx, "operator_keys", id, res); err != nil {
		return nil, err
	}
	if err := s.operatorKeyDecisionLanded(ctx, id, res); err != nil {
		return nil, err
	}
	return s.OperatorKey(ctx, id)
}

// CollectOperatorKey returns the secret exactly once and clears it.
//
// One-time delivery is what keeps a live bearer token out of the database for
// longer than it takes to hand it over. A second attempt gets
// ErrOperatorKeyAlreadyDelivered rather than silence, so a person who lost the
// key learns they need a new one instead of concluding the page is broken. It
// is CollectOperatorKeyAs with no holder identity, so both take the same
// checks.
func (s *Store) CollectOperatorKey(ctx context.Context, id, handle string) (string, error) {
	return s.CollectOperatorKeyAs(ctx, id, handle, "")
}

// RevokeOperatorKey ends a key's life. The caller removes the key file; the
// portal stops accepting it within one reload interval.
//
// With a site configured the revocation is also a row of the ledger
// goat_revocations (ledger.go), written in the same transaction and once per
// key however often it is revoked, here or at another site. Every read takes
// the key's revocation from the ledger, so another site's later write to the
// row does not make the key active again.
func (s *Store) RevokeOperatorKey(ctx context.Context, id, revokedBy, note string) (*OperatorKey, error) {
	// One transaction with the row locked from the read to the write: a
	// decision racing the revoke waits, then finds the key revoked and reports
	// that (ErrOperatorKeyWrongState), so a revoke always wins.
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("revoke operator key: begin: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	var status string
	err = tx.GetContext(ctx, &status, `SELECT status FROM operator_keys WHERE id = $1 FOR UPDATE`, id)
	if errors.Is(err, sqlErrNoRows()) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("revoke operator key: %w", err)
	}
	if s.hasLedger() {
		if err := s.writeRevocation(ctx, tx, LedgerOperatorKey, id, revokedBy); err != nil {
			return nil, err
		}
	}
	if s.localSecrets {
		if err := dropOperatorKeySecret(ctx, tx, id); err != nil {
			return nil, err
		}
	}
	if status == OperatorKeyRevoked {
		if err := tx.Commit(); err != nil {
			return nil, fmt.Errorf("revoke operator key: commit: %w", err)
		}
		return s.OperatorKey(ctx, id) // idempotent: revoking twice is not an error worth raising
	}
	if operatorKeyRevokeAfterRead != nil {
		operatorKeyRevokeAfterRead(id)
	}
	res, err := tx.ExecContext(ctx, `
		UPDATE operator_keys
		   SET status = $1, secret = '', revoked_by = $2, revoked_at = $3, note = $4
		 WHERE id = $5 AND status = $6`,
		OperatorKeyRevoked, revokedBy, time.Now().Unix(), strings.TrimSpace(note), id, status)
	if err != nil {
		return nil, fmt.Errorf("revoke operator key: %w", err)
	}
	if n, err := res.RowsAffected(); err != nil {
		return nil, fmt.Errorf("revoke operator key: count affected rows: %w", err)
	} else if n != 1 {
		return nil, fmt.Errorf("%w: changed since it was read", ErrOperatorKeyWrongState)
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("revoke operator key: commit: %w", err)
	}
	return s.OperatorKey(ctx, id)
}

// OperatorKey fetches one row by id.
func (s *Store) OperatorKey(ctx context.Context, id string) (*OperatorKey, error) {
	rows, err := s.queryOperatorKeys(ctx, `WHERE id = $1`, id)
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, ErrNotFound
	}
	return rows[0], nil
}

// activeOperatorKeyBeside returns the id of another active key for row's
// handle and env, or "".
func (s *Store) activeOperatorKeyBeside(ctx context.Context, row *OperatorKey) (string, error) {
	var id string
	err := s.db.GetContext(ctx, &id, `SELECT id FROM `+s.operatorKeysFrom()+` WHERE handle = $1 AND env = $2 AND status = $3 AND id <> $4
		ORDER BY id LIMIT 1`, row.Handle, row.Env, OperatorKeyActive, row.ID)
	if errors.Is(err, sqlErrNoRows()) {
		return "", nil
	}
	if err != nil {
		return "", fmt.Errorf("read active operator keys: %w", err)
	}
	return id, nil
}

// LiveOperatorKeyFor returns the requested-or-active row for a handle in an
// env, or nil. "Live" excludes rejected and revoked, which are history.
func (s *Store) LiveOperatorKeyFor(ctx context.Context, handle, env string) (*OperatorKey, error) {
	rows, err := s.queryOperatorKeys(ctx,
		`WHERE handle = $1 AND env = $2 AND status IN ($3, $4) ORDER BY created_at DESC`,
		handle, strings.TrimSpace(env), OperatorKeyRequested, OperatorKeyActive)
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return rows[0], nil
}

// ListOperatorKeys returns rows filtered by status ("" = all), newest first.
func (s *Store) ListOperatorKeys(ctx context.Context, status string) ([]*OperatorKey, error) {
	if strings.TrimSpace(status) == "" {
		return s.queryOperatorKeys(ctx, `ORDER BY created_at DESC`)
	}
	return s.queryOperatorKeys(ctx, `WHERE status = $1 ORDER BY created_at DESC`, status)
}

// ActiveOperatorKeys returns the rows whose keys the portal should be
// accepting. Used to reconcile the on-host key directory against the record —
// the directory is what the portal reads, so a row and a file disagreeing means
// somebody has access the record does not describe, or the reverse.
func (s *Store) ActiveOperatorKeys(ctx context.Context, env string) ([]*OperatorKey, error) {
	if strings.TrimSpace(env) == "" {
		return s.queryOperatorKeys(ctx, `WHERE status = $1 ORDER BY handle`, OperatorKeyActive)
	}
	return s.queryOperatorKeys(ctx, `WHERE status = $1 AND env = $2 ORDER BY handle`,
		OperatorKeyActive, strings.TrimSpace(env))
}

func (s *Store) queryOperatorKeys(ctx context.Context, where string, args ...any) ([]*OperatorKey, error) {
	q := `SELECT id, created_at, handle, email, env, reason, status, fingerprint,
	             secret, decided_by, decided_at, delivered_at, revoked_by, revoked_at, note,
	             COALESCE((SELECT r.requested_by FROM operator_key_requesters r WHERE r.id = operator_keys.id), '')
	        FROM ` + s.operatorKeysFrom() + ` ` + where
	rows, err := s.db.QueryContext(ctx, q, args...)
	if err != nil {
		return nil, fmt.Errorf("query operator keys: %w", err)
	}
	defer rows.Close()
	var out []*OperatorKey
	for rows.Next() {
		k := &OperatorKey{}
		if err := rows.Scan(&k.ID, &k.CreatedAt, &k.Handle, &k.Email, &k.Env, &k.Reason,
			&k.Status, &k.Fingerprint, &k.Secret, &k.DecidedBy, &k.DecidedAt,
			&k.DeliveredAt, &k.RevokedBy, &k.RevokedAt, &k.Note, &k.RequestedBy); err != nil {
			return nil, fmt.Errorf("scan operator key: %w", err)
		}
		out = append(out, k)
	}
	return out, rows.Err()
}

// ActiveHandles satisfies opkeys.ActiveLister: the handles whose keys the
// portal should be accepting for a goatnet.
func (s *Store) ActiveHandles(ctx context.Context, env string) ([]string, error) {
	rows, err := s.ActiveOperatorKeys(ctx, env)
	if err != nil {
		return nil, err
	}
	out := make([]string, 0, len(rows))
	for _, r := range rows {
		out = append(out, r.Handle)
	}
	return out, nil
}

// RevokedHandles lists the handles of REVOKED rows the console actually issued
// a key for (a fingerprint is set only at approval), for the reconcile that
// writes missing revocation tombstones (GHSA-2w7v). A withdrawn, never-approved
// request is excluded: tombstoning it would disable an env-tier key nobody
// decided to revoke.
func (s *Store) RevokedHandles(ctx context.Context, env string) ([]string, error) {
	var rows []*OperatorKey
	var err error
	if strings.TrimSpace(env) == "" {
		rows, err = s.queryOperatorKeys(ctx, `WHERE status = $1 AND fingerprint <> '' ORDER BY handle`, OperatorKeyRevoked)
	} else {
		rows, err = s.queryOperatorKeys(ctx, `WHERE status = $1 AND fingerprint <> '' AND env = $2 ORDER BY handle`,
			OperatorKeyRevoked, strings.TrimSpace(env))
	}
	if err != nil {
		return nil, err
	}
	out := make([]string, 0, len(rows))
	for _, r := range rows {
		out = append(out, r.Handle)
	}
	return out, nil
}

// UncollectedOperatorKeys lists ACTIVE keys nobody has ever collected, oldest
// approval first.
//
// This state is invisible everywhere else. The key is live —
// the file is on disk and the portal accepts it — but the person it belongs to
// has never seen the secret, so from their side they have no credential and no
// signal that anything is waiting. Before the approval email existed the only
// way into this state was silence; now it is somebody who did not read the
// mail, which is rarer but not rare.
//
// `olderThan` filters to rows approved before that unix time, so a caller can
// ignore the minutes between an approval and the person collecting.
func (s *Store) UncollectedOperatorKeys(ctx context.Context, olderThan int64) ([]*OperatorKey, error) {
	var out []*OperatorKey
	err := s.db.SelectContext(ctx, &out,
		`SELECT id, created_at, handle, email, env, reason, status, fingerprint,
		        secret, decided_by, decided_at, delivered_at, revoked_by, revoked_at, note
		   FROM `+s.operatorKeysFrom()+`
		   WHERE status = $1 AND delivered_at = 0 AND secret <> '' AND decided_at < $2
		   ORDER BY decided_at ASC`,
		OperatorKeyActive, olderThan)
	if err != nil {
		return nil, err
	}
	return out, nil
}

// KnownHandles is every handle this console has an operator-key row for, in any
// state. It is what tells a reconcile which grants are ITS to enforce: a file
// for a handle with no row was written by somebody else (a service's own
// ansible role, or an operator before this registry existed), and removing it
// would be the console asserting ownership of a credential it never created.
func (s *Store) KnownHandles(ctx context.Context, env string) ([]string, error) {
	var rows []*OperatorKey
	var err error
	if strings.TrimSpace(env) == "" {
		rows, err = s.queryOperatorKeys(ctx, `ORDER BY handle`)
	} else {
		rows, err = s.queryOperatorKeys(ctx, `WHERE env = $1 ORDER BY handle`, strings.TrimSpace(env))
	}
	if err != nil {
		return nil, err
	}
	seen := map[string]bool{}
	out := make([]string, 0, len(rows))
	for _, r := range rows {
		if !seen[r.Handle] {
			seen[r.Handle] = true
			out = append(out, r.Handle)
		}
	}
	return out, nil
}

// operatorKeyDecisionLanded returns nil when a decision's guarded UPDATE
// changed the row, and ErrOperatorKeyWrongState with the key's current state
// when the key was no longer requested.
func (s *Store) operatorKeyDecisionLanded(ctx context.Context, id string, res sql.Result) error {
	n, err := res.RowsAffected()
	if err != nil {
		return fmt.Errorf("operator key decision: count affected rows: %w", err)
	}
	if n == 1 {
		return nil
	}
	row, err := s.OperatorKey(ctx, id)
	if err != nil {
		return err
	}
	return fmt.Errorf("%w: %s", ErrOperatorKeyWrongState, row.Status)
}

package onboardstore

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/jmoiron/sqlx"
)

var ErrSecurityAdvanceQueued = errors.New("the person or invitation changed; reload the record")

// Only the hub (or single-site console) delivers invitations. Keep its queue
// and outcomes off the replicated proposal row, whose departures any site can
// write. This table needs no schema-version bump: the previous binary can
// open the same database without seeing an unknown proposal column.
func (s *Store) openSecurityAdvance(ctx context.Context) error {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock(hashtext('onboard_security_advance'))`); err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx, `CREATE TABLE IF NOT EXISTS onboard_security_advance (
		proposal_id TEXT COLLATE "C" PRIMARY KEY,
		pending TEXT COLLATE "C" NOT NULL DEFAULT '',
		history TEXT COLLATE "C" NOT NULL DEFAULT '[]',
		closed BOOLEAN NOT NULL DEFAULT false,
		verified_for BIGINT NOT NULL DEFAULT -1
	)`); err != nil {
		return err
	}
	var oldColumn bool
	if err := tx.GetContext(ctx, &oldColumn, `SELECT EXISTS (SELECT 1 FROM pg_attribute
	    WHERE attrelid='onboard_proposals'::regclass AND attname='security_advance_pending' AND NOT attisdropped)`); err != nil {
		return err
	}
	if oldColumn {
		// Preserve intents from databases opened by an earlier build of this PR.
		if s.site.SingleSite() || s.site.IsHub() {
			owned, args := s.ownerFilter("owner_site", nil)
			if _, err := tx.ExecContext(ctx, `INSERT INTO onboard_security_advance (proposal_id, pending)
			    SELECT id, security_advance_pending FROM onboard_proposals WHERE security_advance_pending<>''`+
				owned+` ON CONFLICT (proposal_id) DO NOTHING`, args...); err != nil {
				return err
			}
		}
		if _, err := tx.ExecContext(ctx, `ALTER TABLE onboard_proposals DROP COLUMN security_advance_pending`); err != nil {
			return err
		}
	}
	return tx.Commit()
}

type securityAdvanceState struct {
	Pending string `db:"pending"`
	History string `db:"history"`
	Closed  bool   `db:"closed"`
}

func securityAdvanceAt(ctx context.Context, tx *sqlx.Tx, id string) (securityAdvanceState, error) {
	st := securityAdvanceState{History: "[]"}
	err := tx.GetContext(ctx, &st, `SELECT pending, history, closed FROM onboard_security_advance WHERE proposal_id=$1`, id)
	if errors.Is(err, sql.ErrNoRows) {
		err = nil
	}
	return st, err
}

func saveSecurityAdvance(ctx context.Context, tx *sqlx.Tx, id string, st securityAdvanceState) error {
	_, err := tx.ExecContext(ctx, `INSERT INTO onboard_security_advance (proposal_id,pending,history,closed)
	    VALUES ($1,$2,$3,$4) ON CONFLICT (proposal_id) DO UPDATE SET
	    pending=EXCLUDED.pending, history=EXCLUDED.history, closed=EXCLUDED.closed`, id, st.Pending, st.History, st.Closed)
	return err
}

func appendSecurityAdvance(history string, record json.RawMessage) (string, error) {
	var records []json.RawMessage
	if err := json.Unmarshal([]byte(history), &records); err != nil {
		return "", err
	}
	result, err := json.Marshal(append(records, record))
	return string(result), err
}

func (st *securityAdvanceState) consume(state string) error {
	var record map[string]json.RawMessage
	if err := json.Unmarshal([]byte(st.Pending), &record); err != nil || record == nil {
		return errors.New("the approved security-notice invitation is unreadable")
	}
	record["state"] = json.RawMessage(fmt.Sprintf("%q", state))
	raw, err := json.Marshal(record)
	if err != nil {
		return err
	}
	st.History, err = appendSecurityAdvance(st.History, raw)
	st.Pending = ""
	return err
}

func cancelSecurityAdvance(ctx context.Context, tx *sqlx.Tx, id string) error {
	st, err := securityAdvanceAt(ctx, tx, id)
	if err != nil || st.Pending == "" {
		return err
	}
	if err := st.consume("unresolved"); err != nil {
		return err
	}
	return saveSecurityAdvance(ctx, tx, id, st)
}

// ApproveReviewedProposal binds an optional invitation to the same transaction
// as approval of the reviewed proposal. Ordinary approvals need no queue row.
func (s *Store) ApproveReviewedProposal(ctx context.Context, p *Proposal, actor, note, intent string) error {
	owned, args := s.ownerFilter("owner_site",
		[]any{ProposalApproved, actor, time.Now().Unix(), note, p.ID, ProposalSponsorApproved, p.Email, p.Handle, p.ManifestJSON})
	update := `UPDATE onboard_proposals SET status=$1, decided_by=$2, decided_at=$3, note=$4
	    WHERE id=$5 AND status=$6 AND email=$7 AND handle=$8 AND manifest_json=$9` + owned
	if intent == "" {
		res, err := s.execAdmitted7788(ctx, p.ID, ProposalApproved, update, args...)
		return s.checkSecurityAdvanceWrite(ctx, p.ID, res, err)
	}
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	current, err := lockSecurityAdvanceProposal(ctx, tx, p.ID)
	if err != nil {
		return err
	}
	if err := s.admitRunnerQueue7788(ctx, current, ProposalApproved); err != nil {
		return err
	}
	res, err := tx.ExecContext(ctx, update, args...)
	if err := s.checkSecurityAdvanceWrite(ctx, p.ID, res, err); err != nil {
		return err
	}
	if err := queueSecurityAdvance(ctx, tx, p, intent); err != nil {
		return err
	}
	return commitError(tx.Commit())
}

func (s *Store) checkSecurityAdvanceWrite(ctx context.Context, id string, res sql.Result, err error) error {
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err == nil && n != 1 {
		return s.noRowErr(ctx, "onboard_proposals", id, ErrNotFound)
	}
	return err
}

func lockSecurityAdvanceProposal(ctx context.Context, tx *sqlx.Tx, id string) (*Proposal, error) {
	var p Proposal
	err := tx.GetContext(ctx, &p, `SELECT * FROM onboard_proposals WHERE id=$1 FOR UPDATE`, id)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	return &p, err
}

func queueSecurityAdvance(ctx context.Context, tx *sqlx.Tx, p *Proposal, intent string) error {
	st, err := securityAdvanceAt(ctx, tx, p.ID)
	if err != nil {
		return err
	}
	expected := p.SecurityAdvanceHistory
	if expected == "" {
		expected = "[]"
	}
	if st.Closed || st.Pending != "" || st.History != expected {
		return ErrSecurityAdvanceQueued
	}
	st.Pending = intent
	return saveSecurityAdvance(ctx, tx, p.ID, st)
}

func (s *Store) QueueSecurityAdvance(ctx context.Context, p *Proposal, intent string) error {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	current, err := lockSecurityAdvanceProposal(ctx, tx, p.ID)
	if err != nil {
		return err
	}
	if !s.owns(current.OwnerSite) {
		return ErrNotOwnerSite
	}
	if (current.Status != ProposalOnboarded && current.Status != ProposalEnrolled) ||
		current.Email != p.Email || current.Handle != p.Handle || current.ManifestJSON != p.ManifestJSON ||
		current.RepoGrantsJSON != p.RepoGrantsJSON && p.RepoGrantsJSON != "" {
		return ErrSecurityAdvanceQueued
	}
	if err := queueSecurityAdvance(ctx, tx, p, intent); err != nil {
		return err
	}
	return tx.Commit()
}

// ProcessSecurityAdvance consumes the durable intent before calling GitHub.
// Delivery, lifecycle changes at this site, and finish preparation all lock
// the proposal first. Grant writes themselves only touch the local table.
func (s *Store) ProcessSecurityAdvance(ctx context.Context, id string, apply func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error)) (*Proposal, error) {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()
	var p Proposal
	owned, args := s.ownerFilter("p.owner_site", []any{ProposalOnboarded, ProposalEnrolled, id})
	err = tx.GetContext(ctx, &p, `SELECT p.* FROM onboard_proposals p
	    JOIN onboard_security_advance a ON a.proposal_id=p.id
	    WHERE p.status IN ($1,$2) AND ($3='' OR p.id=$3) AND a.pending<>'' AND NOT a.closed`+
		owned+` ORDER BY p.decided_at,p.id LIMIT 1 FOR UPDATE OF p SKIP LOCKED`, args...)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	st, err := securityAdvanceAt(ctx, tx, p.ID)
	if err != nil || st.Closed || st.Pending == "" {
		return nil, err
	}
	p.SecurityAdvancePending = st.Pending
	previous := st.History
	if err := st.consume("unresolved"); err != nil {
		return nil, err
	}
	if err := saveSecurityAdvance(ctx, tx, p.ID, st); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}

	delivery, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, err
	}
	defer func() { _ = delivery.Rollback() }()
	current, err := lockSecurityAdvanceProposal(ctx, delivery, p.ID)
	if err != nil {
		return nil, err
	}
	if !s.owns(current.OwnerSite) || (current.Status != ProposalOnboarded && current.Status != ProposalEnrolled) {
		return nil, nil
	}
	latest, err := securityAdvanceAt(ctx, delivery, p.ID)
	if err != nil || latest.Closed || latest.Pending != "" || latest.History != st.History {
		return nil, err
	}
	current.SecurityAdvancePending = p.SecurityAdvancePending
	history, err := securityAdvanceHistory(current.RepoGrantsJSON, previous)
	if err != nil {
		return nil, err
	}
	record, err := apply(ctx, current, history)
	if err != nil {
		return nil, err
	}
	latest.History, err = appendSecurityAdvance(previous, record)
	if err != nil {
		return nil, err
	}
	if err := saveSecurityAdvance(ctx, delivery, p.ID, latest); err != nil {
		return nil, err
	}
	if err := delivery.Commit(); err != nil {
		return nil, err
	}
	return current, nil
}

func securityAdvanceHistory(legacy, history string) ([]json.RawMessage, error) {
	var old, current []json.RawMessage
	if legacy != "" {
		if err := json.Unmarshal([]byte(legacy), &old); err != nil {
			return nil, err
		}
	}
	if history != "" {
		if err := json.Unmarshal([]byte(history), &current); err != nil {
			return nil, err
		}
	}
	return append(old, current...), nil
}

type SecurityAdvanceBinding struct {
	Repository string `json:"repository"`
	GitHubID   int64  `json:"github_id"`
}

const SecurityAdvanceSource = "security-advance-explicit"

func securityAdvanceBindings(p *Proposal, history string) ([]SecurityAdvanceBinding, error) {
	records, err := securityAdvanceHistory(p.RepoGrantsJSON, history)
	if err != nil {
		return nil, err
	}
	bindings := []SecurityAdvanceBinding{}
	seen := make(map[SecurityAdvanceBinding]bool)
	for _, raw := range records {
		var record struct {
			SecurityAdvanceBinding
			Source string `json:"source"`
		}
		if err := json.Unmarshal(raw, &record); err != nil {
			return nil, err
		}
		if record.Source != SecurityAdvanceSource {
			continue
		}
		binding := record.SecurityAdvanceBinding
		if binding.Repository == "" || binding.GitHubID <= 0 {
			return nil, errors.New("the security-notice account binding is incomplete")
		}
		if !seen[binding] {
			bindings = append(bindings, binding)
			seen[binding] = true
		}
	}
	return bindings, nil
}

// PrepareSecurityAdvanceFinish requires the departure to have reached the hub,
// waits for any delivery holding the proposal lock, and prevents new delivery
// even if the proposal's replicated status later changes.
func (s *Store) PrepareSecurityAdvanceFinish(ctx context.Context, id string) (*Proposal, []SecurityAdvanceBinding, error) {
	if !s.site.SingleSite() && !s.site.IsHub() {
		return nil, nil, ErrNotOwnerSite
	}
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, nil, err
	}
	defer func() { _ = tx.Rollback() }()
	p, err := lockSecurityAdvanceProposal(ctx, tx, id)
	if err != nil {
		return nil, nil, err
	}
	if !slices.Contains(DepartureStatuses, p.Status) {
		return nil, nil, ErrFinishNotDeparted
	}
	st, err := securityAdvanceAt(ctx, tx, id)
	if err != nil {
		return nil, nil, err
	}
	if st.Pending != "" {
		if err := st.consume("canceled"); err != nil {
			return nil, nil, err
		}
	}
	bindings, err := securityAdvanceBindings(p, st.History)
	if err != nil {
		return nil, nil, err
	}
	st.Closed = true
	if err := saveSecurityAdvance(ctx, tx, id, st); err != nil {
		return nil, nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, nil, err
	}
	p.SecurityAdvanceHistory = st.History
	return p, bindings, nil
}

func SecurityAdvanceFinishBindings(p *Proposal) ([]SecurityAdvanceBinding, error) {
	return securityAdvanceBindings(p, p.SecurityAdvanceHistory)
}

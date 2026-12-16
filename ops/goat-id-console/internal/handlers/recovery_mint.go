package handlers

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// The reasons a recovery code is minted, as recovery_code_mints records them.
const (
	mintReasonCreated = "first sign-in of an identity an administrator created"
	mintReasonAdmin   = "recovery link an administrator asked for"
	mintReasonInvite  = "first sign-in of an identity created from an invite"
	mintReasonWelcome = "first sign-in in an onboarding welcome package"
)

// errNoMintRecord refuses a mint where no store can record it.
var errNoMintRecord = errors.New("no onboarding store to record the recovery code in, so none is minted")

// mintRecoveryRecorded mints a recovery code for one identity and records the
// mint in recovery_code_mints (ADR 1319 decision 11: every mint writes a
// record). A code whose record cannot be written is never returned, so it
// is never shown or sent: it expires unused. minter is the person or the
// named process that asked for it.
func (s *Server) mintRecoveryRecorded(ctx context.Context, cli *kratos.Client, identityID, minter, reason string) (*kratos.RecoveryLink, error) {
	return s.mintRecoveryApproved(ctx, cli, identityID, minter, reason, "")
}

// mintRecoveryApproved is mintRecoveryRecorded for a code a second person
// approved: approver goes into the record.
func (s *Server) mintRecoveryApproved(ctx context.Context, cli *kratos.Client, identityID, minter, reason, approver string) (*kratos.RecoveryLink, error) {
	if s.Onboard == nil {
		return nil, errNoMintRecord
	}
	rl, err := cli.MintRecoveryLink(ctx, identityID)
	if err != nil {
		return nil, err
	}
	now := time.Now()
	expires := rl.ExpiresAt
	if expires.IsZero() {
		return nil, fmt.Errorf("kratos returned recovery code for %s with no expiry; it is not shown", identityID)
	}
	if _, err := s.Onboard.RecordRecoveryMint(ctx, onboardstore.RecoveryMint{
		Subject:   identityID,
		Minter:    minter,
		MintedAt:  now.Unix(),
		ExpiresAt: expires.Unix(),
		Reason:    reason,
		Approver:  approver,
	}); err != nil {
		return nil, fmt.Errorf("the recovery code for %s was minted but its record was not written, so it is not shown: %w", identityID, err)
	}
	return rl, nil
}

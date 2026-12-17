package handlers

import (
	"errors"
	"fmt"
	"net/http"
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
func (s *Server) mintRecoveryRecorded(r *http.Request, cli *kratos.Client, identityID, minter, reason string) (*kratos.RecoveryLink, error) {
	return s.mintRecoveryApproved(r, cli, identityID, minter, reason, "")
}

// mintRecoveryApproved is mintRecoveryRecorded for a code a second person
// approved: approver goes into the record.
func (s *Server) mintRecoveryApproved(r *http.Request, cli *kratos.Client, identityID, minter, reason, approver string) (*kratos.RecoveryLink, error) {
	ctx := r.Context()
	if s.Onboard == nil {
		return nil, errNoMintRecord
	}
	rl, err := cli.MintRecoveryLink(ctx, identityID, s.recoveryLifespan())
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
	s.noticeRecoveryMint(r, cli, identityID, minter, approver, reason, now, expires)
	return rl, nil
}

// noticeRecoveryMint tells the person a recovery code was minted for their
// account, by whom and when, at the address Kratos holds for them (ADR 1319
// decision 11). The notice never carries the code. A notice that cannot be
// sent is audited (sendOnboardNotice); the mint stands, because its record
// is already written.
func (s *Server) noticeRecoveryMint(r *http.Request, cli *kratos.Client, identityID, minter, approver, reason string, at, expires time.Time) {
	id, err := cli.GetIdentity(r.Context(), identityID)
	if err != nil {
		s.emitAuditWithInviteToken(r, Actor{Email: "console-recovery"}, "recovery_mint_notice", identityID, "", nil,
			map[string]interface{}{"subject": identityID}, false, "error", "address of record unreadable: "+err.Error())
		return
	}
	to := id.Email()
	if to == "" {
		s.emitAuditWithInviteToken(r, Actor{Email: "console-recovery"}, "recovery_mint_notice", identityID, "", nil,
			map[string]interface{}{"subject": identityID}, false, "error", "the identity holds no address of record")
		return
	}
	subject, body := recoveryMintNoticeEmail(to, minter, approver, reason, at, expires)
	s.sendOnboardNotice(r, "recovery_mint_notice", identityID, []string{to}, subject, body,
		map[string]interface{}{"subject": identityID, "minter": minter, "approver": approver})
}

// recoveryMintNoticeEmail is the notice's subject and body. Pure, so the
// wording is testable without a mailer; it takes no code, so none can leak.
// A first sign-in (an account just created, an invite, a welcome package)
// reads as one, and a process that minted is named in words, never by its
// audit placeholder.
func recoveryMintNoticeEmail(to, minter, approver, reason string, at, expires time.Time) (subject, body string) {
	first := reason == mintReasonCreated || reason == mintReasonInvite || reason == mintReasonWelcome
	by := minterInWords(minter)
	when := at.UTC().Format("2006-01-02 15:04 MST")
	var b string
	if first {
		subject = "Your first sign-in code was made"
		b = fmt.Sprintf("A one-time code for the first sign-in to the account %s was made at %s, %s.\r\n", to, when, by)
	} else {
		subject = "A recovery code was made for your account"
		b = fmt.Sprintf("A one-time recovery code for the account %s was made at %s, %s.\r\n", to, when, by)
	}
	if approver != "" {
		b += fmt.Sprintf("%s approved it.\r\n", approver)
	}
	b += fmt.Sprintf("It signs in until %s and only once.\r\n\r\n", expires.UTC().Format("2006-01-02 15:04 MST"))
	b += "This notice does not carry the code.\r\n"
	if first {
		b += "If you are not expecting to join, tell the sponsor who invited you or an administrator now.\r\n"
	} else {
		b += "If you did not ask for a new code, tell your sponsor or an administrator now.\r\n"
	}
	return subject, b
}

// minterInWords says who made a code: a person by their address, the
// console's own processes in words.
func minterInWords(minter string) string {
	switch minter {
	case "<invite-redemption>":
		return "when the invitation was accepted"
	case "<onboarding-welcome>":
		return "for the onboarding welcome package"
	}
	return "by " + minter
}

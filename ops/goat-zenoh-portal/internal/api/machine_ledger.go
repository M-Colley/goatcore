// SPDX-License-Identifier: Apache-2.0

package api

import (
	"context"
	"fmt"
	"log/slog"
	"net/http"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/netbirdledger"
)

// machineLedger is NetBird's revocation ledger (ADR 1193, rule X5) for the
// machine revoke and the machine mint.
type machineLedger interface {
	Enabled() bool
	RecordMachine(ctx context.Context, handle, actor string) (int, error)
	MachineRevoked(ctx context.Context, handle string) (bool, error)
}

// brokenLedger answers every call with the error that kept the ledger from
// opening, so a mistyped DSN refuses each revoke and mint instead of letting
// them run unrecorded.
type brokenLedger struct{ err error }

func (b brokenLedger) Enabled() bool { return true }
func (b brokenLedger) RecordMachine(context.Context, string, string) (int, error) {
	return 0, b.err
}
func (b brokenLedger) MachineRevoked(context.Context, string) (bool, error) { return false, b.err }

func openMachineLedger(dsn string) machineLedger {
	l, err := netbirdledger.New(dsn)
	if err != nil {
		slog.Error("NetBird ledger not opened; every machine revoke and mint will be refused until PORTAL_NETBIRD_LEDGER_DSN is corrected", "err", err)
		return brokenLedger{err: err}
	}
	if l == nil {
		return nil
	}
	return l
}

// ledgerEnabled reports whether a NetBird ledger is configured.
func (s *Server) ledgerEnabled() bool { return s.nbLedger != nil && s.nbLedger.Enabled() }

// machineHandleOfKey is the machine handle a setup key name belongs to: the
// mint names a machine's key machine-<handle>.
func machineHandleOfKey(keyName string) (string, bool) {
	h, ok := strings.CutPrefix(keyName, "machine-")
	return h, ok && h != ""
}

// refuseRevokedMachine refuses a key for a machine that stands revoked in
// NetBird's ledger at this site: NetBird's store would refuse the key, and
// the portal says why, before it allocates anything at the mgmt server.
func (s *Server) refuseRevokedMachine(ctx context.Context, keyName string) *mintFailure {
	h, ok := machineHandleOfKey(keyName)
	if !ok || !s.ledgerEnabled() {
		return nil
	}
	revoked, err := s.nbLedger.MachineRevoked(ctx, h)
	if err != nil {
		return &mintFailure{http.StatusBadGateway, "netbird_subject",
			fmt.Sprintf("could not read NetBird's revocation ledger for machine %q: %v. Nothing was minted.", h, err)}
	}
	if revoked {
		return &mintFailure{http.StatusConflict, "machine_revoked",
			fmt.Sprintf("machine %q stands revoked in NetBird's revocation ledger (ledger kind netbird.subject), so NetBird refuses a key for it. Nothing was minted. Using the handle again is a reinstatement, an operator decision made in NetBird's database: SELECT goat_reinstate('netbird.subject', s, '<operator>') FROM unnest(goat_netbird_machine_subjects('%s')) s;", h, h)}
	}
	return nil
}

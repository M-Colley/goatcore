// SPDX-License-Identifier: Apache-2.0

package api

import "context"

// MachineLedgerFake stands in for NetBird's revocation ledger in tests.
type MachineLedgerFake struct {
	Revoked   map[string]bool
	Recorded  []string
	RecordErr error
	ReadErr   error
}

func (f *MachineLedgerFake) Enabled() bool { return true }

func (f *MachineLedgerFake) RecordMachine(_ context.Context, handle, _ string) (int, error) {
	if f.RecordErr != nil {
		return 0, f.RecordErr
	}
	f.Recorded = append(f.Recorded, handle)
	if f.Revoked[handle] {
		return 0, nil
	}
	if f.Revoked == nil {
		f.Revoked = map[string]bool{}
	}
	f.Revoked[handle] = true
	return 3, nil
}

func (f *MachineLedgerFake) MachineRevoked(_ context.Context, handle string) (bool, error) {
	if f.ReadErr != nil {
		return false, f.ReadErr
	}
	return f.Revoked[handle], nil
}

// SetMachineLedger replaces the server's NetBird ledger.
func (s *Server) SetMachineLedger(l machineLedger) { s.nbLedger = l }

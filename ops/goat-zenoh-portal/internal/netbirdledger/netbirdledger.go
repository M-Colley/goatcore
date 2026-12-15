// SPDX-License-Identifier: Apache-2.0

// Package netbirdledger records a retired machine in NetBird's revocation
// ledger (ADR 1193, rule X5) and asks whether a machine stands revoked there.
//
// The portal cuts a machine through the NetBird management API, which acts
// only on the keys and peers this site can list. A key minted or a peer
// enrolled for the same machine at another site while the sites were cut off
// has ids the cut never saw. Recording the machine's subject (ledger kind
// netbird.subject) makes every site cut those when the row arrives, and makes
// each site's store refuse a new key for the machine while it stands.
//
// The portal connects to NetBird's database as a role whose only rights there
// are EXECUTE on goat_revoke_netbird_machine and goat_netbird_machine_revoked
// (ops/postgres/spock/revocation-guard/netbird.sql); it reads and writes no
// NetBird table.
package netbirdledger

import (
	"context"
	"fmt"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Ledger is NetBird's revocation ledger as the portal sees it. A nil *Ledger
// is disabled.
type Ledger struct {
	pool *pgxpool.Pool
}

// New prepares a ledger connection from a Postgres DSN without connecting.
// An empty DSN returns (nil, nil): the ledger is disabled.
func New(dsn string) (*Ledger, error) {
	if strings.TrimSpace(dsn) == "" {
		return nil, nil
	}
	cfg, err := poolConfig(dsn)
	if err != nil {
		return nil, err
	}
	pool, err := pgxpool.NewWithConfig(context.Background(), cfg)
	if err != nil {
		return nil, fmt.Errorf("NetBird ledger: %w", err)
	}
	return &Ledger{pool: pool}, nil
}

// poolConfig is the ledger's pool configuration. pgx reads sslrootcert when it
// parses a DSN, and the pool reuses that parse for every connection it opens.
// The SPIFFE helper rewrites the SVID and bundle files each time the SVID
// rotates, so the pool parses the DSN again before each new connection and
// takes the connection settings of that parse: a connection opened after a
// rotation presents the current certificate and trusts the current bundle.
func poolConfig(dsn string) (*pgxpool.Config, error) {
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		return nil, fmt.Errorf("PORTAL_NETBIRD_LEDGER_DSN does not parse: %w", err)
	}
	cfg.MaxConns = 2
	cfg.BeforeConnect = func(_ context.Context, cc *pgx.ConnConfig) error {
		fresh, err := pgx.ParseConfig(dsn)
		if err != nil {
			return fmt.Errorf("NetBird ledger: reading the TLS files named in PORTAL_NETBIRD_LEDGER_DSN: %w", err)
		}
		// pgx keeps the sslcert and sslkey loader beside the TLS settings it
		// belongs to, inside pgconn.Config, so the whole of it is taken: the TLS
		// settings alone would connect without a client certificate. The
		// pool's connect timeout stays, and so do its runtime parameters:
		// pgxpool.ParseConfig removes the pool_* options from them and
		// pgx.ParseConfig does not, and PostgreSQL refuses a connection that
		// sends one.
		timeout, params := cc.ConnectTimeout, cc.RuntimeParams
		cc.Config = fresh.Config
		cc.ConnectTimeout, cc.RuntimeParams = timeout, params
		return nil
	}
	return cfg, nil
}

// Enabled reports whether a DSN was configured.
func (l *Ledger) Enabled() bool { return l != nil && l.pool != nil }

// RecordMachine records the machine's subject at this site and cuts its keys
// and peers here. It returns how many subject forms it recorded; 0 when the
// machine already stood revoked (the cut runs again).
func (l *Ledger) RecordMachine(ctx context.Context, handle, actor string) (int, error) {
	var n int
	if err := l.pool.QueryRow(ctx, "SELECT goat_revoke_netbird_machine($1, $2)", handle, actor).Scan(&n); err != nil {
		return 0, fmt.Errorf("record machine %q in NetBird's ledger: %w", handle, err)
	}
	return n, nil
}

// MachineRevoked reports whether the machine stands revoked in this site's
// ledger, so a new key for it would be refused.
func (l *Ledger) MachineRevoked(ctx context.Context, handle string) (bool, error) {
	var revoked bool
	if err := l.pool.QueryRow(ctx, "SELECT goat_netbird_machine_revoked($1)", handle).Scan(&revoked); err != nil {
		return false, fmt.Errorf("read machine %q in NetBird's ledger: %w", handle, err)
	}
	return revoked, nil
}

// Close releases the connection pool.
func (l *Ledger) Close() {
	if l.Enabled() {
		l.pool.Close()
	}
}

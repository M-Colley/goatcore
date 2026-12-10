package registry

import (
	"context"
	"fmt"
	"log/slog"
)

// StartFills counts the rows the start fills wrote.
type StartFills struct {
	Labels int // synthetic orgs given fidelity:notional (ADR 1075)
	Grants int // machine grants rekeyed from a handle to its anchor
	Stamps int // custody stamps rekeyed from a handle to its anchor
}

// RunStartFills makes the data fixes a portal makes at start, after SetSite
// and RequireHub (design island-mode-multi-writer.md §5.2):
// the ADR 1075 label fill, and the custodian normalization of the identity
// fragility audit §1.2. Both run only at the hub, or at a portal with no
// site, and write a row only when its value is empty or wrong; away from the
// hub they write nothing, so a restart there cannot rewrite a row the hub has
// changed. A grant whose anchor form already exists is left for the operator
// and logged.
func (r *Registry) RunStartFills(ctx context.Context) (StartFills, error) {
	var n StartFills
	if err := r.db.GetContext(ctx, &n.Labels, `SELECT portal_start_fill_labels()`); err != nil {
		return n, fmt.Errorf("start fill (synthetic -> fidelity:notional): %w", err)
	}
	var c struct {
		Grants  int `db:"grants"`
		Stamps  int `db:"stamps"`
		Skipped int `db:"skipped"`
	}
	if err := r.db.GetContext(ctx, &c, `SELECT grants, stamps, skipped FROM portal_start_normalize_custodians()`); err != nil {
		return n, fmt.Errorf("start fill (normalize machine_grants.custodian): %w", err)
	}
	n.Grants, n.Stamps = c.Grants, c.Stamps
	if c.Skipped > 0 {
		slog.Warn("machine grants carry both a handle-keyed and an anchor-keyed row; leaving both for operator resolution (quota is read from the anchor row)",
			"grants", c.Skipped)
	}
	return n, nil
}

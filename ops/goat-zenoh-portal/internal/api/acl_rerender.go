package api

import (
	"context"
	"log/slog"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// RenderApprovedOrgs renders the router config from this site's registry: each
// approved org the config does not hold yet gains its stanzas. A render that
// adds nothing writes nothing and reloads nothing.
func RenderApprovedOrgs(ctx context.Context, reg *registry.Registry, r *acl.Renderer) error {
	prefixes, err := reg.ApprovedVendorPrefixes(ctx)
	if err != nil {
		return err
	}
	return r.Render(ctx, prefixes)
}

// KeepACLRendered renders the router config every interval until ctx ends.
// Each site renders from its own registry, and an org approved at another
// site arrives by replication with no approval here to trigger a render; the
// timer is what brings it into this site's router config after a cut heals
// (inventory row P42).
func KeepACLRendered(ctx context.Context, reg *registry.Registry, r *acl.Renderer, every time.Duration) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			if err := RenderApprovedOrgs(ctx, reg, r); err != nil && ctx.Err() == nil {
				slog.Warn("acl: periodic render failed", "err", err)
			}
		}
	}
}

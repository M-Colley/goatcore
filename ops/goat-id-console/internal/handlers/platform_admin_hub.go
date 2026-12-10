// SPDX-License-Identifier: Apache-2.0

package handlers

import "fmt"

// ADR 1205 D10: only the goatnet's hub makes a platform admin. At a console
// that knows its site (GOAT_SITE) and is not the hub, every path that would
// make one is refused here, naming the hub: a group change or a new identity
// that adds the platform tier (PLATFORM-ADMIN or ADMINS), an invite bound to
// it, and an approval, restore or retry that puts a platform-tier mint into
// the queue. So the highest tier anyone can grant, sponsor or approve away
// from the hub is IAM-ADMIN. Lowering or removing a platform admin is a
// revocation and stays allowed at every site. A single-site console (no
// GOAT_SITE) and the hub's console are unchanged.
//
// This is the first of the two refusals D10 names; the second is the guard
// trigger on Kratos identities at every other site, which refuses the row
// whatever wrote it.

// platformGrantAwayFromHub returns the refusal for making a platform admin
// at this console, or "" when this console may.
func (s *Server) platformGrantAwayFromHub() string {
	if s.Cfg == nil {
		return ""
	}
	site := s.Cfg.Site
	if site.SingleSite() || site.IsHub() {
		return ""
	}
	return fmt.Sprintf("refused: a platform admin is made only at the goatnet's hub (%s); "+
		"this console is at %s (ADR 1205 D10). Make the grant in the hub's console. "+
		"Lowering or removing a platform admin is allowed here", site.Hub, site.Site)
}

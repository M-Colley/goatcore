//go:build ignore

// The partition harness's way to run the id console's own store code against
// a site's id_console_onboard database, for writes whose console route is not
// built yet. It is not built in place (hence the build constraint):
// admin-stores.sh copies it, without that line, into a scratch copy of
// ops/goat-id-console as cmd/harness-console and builds it there with that
// module's Go image. Every command opens the store as that site's console does
// (onboardstore.Open with GOAT_SITE and GOAT_HUB_SITE).
//
//	harness-console request <dsn> <site> <hub> <subject> <subject email> <requester>
//	        CreateRecoveryRequest (inventory C49): a routine request, valid for
//	        an hour; prints its id
//	harness-console approve <dsn> <site> <hub> <id> <approver> <groups, comma-separated>
//	        ApproveRecoveryRequest, with its RecoveryApprovalCheck (C50); prints
//	        "approved", or "refused: <reason>"
//	harness-console use <dsn> <site> <hub> <id> <requester>
//	        UseRecoveryRequest (C51); prints "used", or "refused: <reason>"
//	harness-console get <dsn> <site> <hub> <id>
//	        GetRecoveryRequest; prints "<site> <approver> <used here>"
package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

func fail(format string, a ...any) {
	fmt.Fprintf(os.Stderr, "harness-console: "+format+"\n", a...)
	os.Exit(1)
}

// refused prints a store refusal as "refused: <reason>"; the store's own
// refusals already begin with "refused: ".
func refused(err error) {
	fmt.Println("refused: " + strings.TrimPrefix(err.Error(), "refused: "))
}

func open(dsn, site, hub string) *onboardstore.Store {
	id, err := siteid.Parse(site, hub)
	if err != nil {
		fail("%v", err)
	}
	if id.SingleSite() {
		fail("a site and a hub are required")
	}
	st, err := onboardstore.Open(dsn, onboardstore.WithSite(id))
	if err != nil {
		fail("open: %v", err)
	}
	return st
}

// harnessID is the identity id the harness gives the person at an address:
// one id per address, as Kratos gives one per identity.
func harnessID(address string) string { return "harness-id:" + strings.ToLower(address) }

func main() {
	if len(os.Args) < 5 {
		fail("usage: harness-console <command> <dsn> <site> <hub> [arg ...]")
	}
	cmd, args := os.Args[1], os.Args[5:]
	st := open(os.Args[2], os.Args[3], os.Args[4])
	defer func() { _ = st.Close() }()
	ctx := context.Background()
	now := time.Now().Unix()
	switch {
	case cmd == "request" && len(args) == 3:
		id, err := st.CreateRecoveryRequest(ctx, onboardstore.RecoveryRequest{
			Subject: args[0], SubjectEmail: args[1], IdP: "tenant", Requester: args[2], RequesterID: harnessID(args[2]),
			Reason: "partition harness", RequestedAt: now, ExpiresAt: now + 3600,
		})
		if err != nil {
			fail("request: %v", err)
		}
		fmt.Println(id)
	case cmd == "approve" && len(args) == 3:
		a := onboardstore.RecoveryApprover{IDs: []string{args[1]}, IdentityID: harnessID(args[1]), Groups: strings.Split(args[2], ",")}
		if err := st.ApproveRecoveryRequest(ctx, args[0], args[1], a, now); err != nil {
			refused(err)
			return
		}
		fmt.Println("approved")
	case cmd == "use" && len(args) == 2:
		if _, err := st.UseRecoveryRequest(ctx, args[0], onboardstore.RecoveryRequester{IdentityID: harnessID(args[1]), Email: args[1]}, now); err != nil {
			refused(err)
			return
		}
		fmt.Println("used")
	case cmd == "get" && len(args) == 1:
		r, err := st.GetRecoveryRequest(ctx, args[0])
		if err != nil {
			fail("get: %v", err)
		}
		fmt.Printf("%s %s %t\n", r.Site, r.Approver, r.UsedHere)
	default:
		fail("unknown command or wrong arguments: %s", strings.Join(os.Args[1:], " "))
	}
}

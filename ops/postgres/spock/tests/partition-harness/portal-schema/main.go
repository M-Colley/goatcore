//go:build ignore

// The partition harness's way to run the portal's own code against a site's
// portal_registry database. It is not built in place (hence the build
// constraint): admin-stores.sh copies it, without that line, into a scratch copy
// of ops/goat-zenoh-portal as cmd/harness-schema and builds it there with that
// module's Go image.
//
//	harness-schema <dsn>                               the registry's MigrateAndOpen, which applies
//	                                                   every migration of this build
//	harness-schema render <dsn> <config> <storage dir> the portal's renderACL: the approved orgs read
//	                                                   from that registry, rendered into the router
//	                                                   config by acl.Render, with no router to signal
//	harness-schema multipub <dsn> <org> <name> <by>    the registry's CreateMultipubTopic, the write behind
//	                                                   POST /api/access/multipub-topics; prints the pool
//	                                                   handle and the topic id
//	harness-schema govern-first-member <dsn> <org> <identity>
//	                                                   the govern reconcile's write (reconcileFirstMember):
//	                                                   NominateGovernAdmin as the portal's own nominator;
//	                                                   prints the nomination id, or "exists"
//	harness-schema schema-upload <dsn> <org> <key pattern> <version> <bytes> <by>
//	                                                   the registry's InsertSchema as uploadSchema calls it,
//	                                                   for the org's topic; prints the row id, or "refused:
//	                                                   <reason>"
//	harness-schema call <dsn> <method> <path> [json]   one request to the portal's own HTTP routes
//	                                                   (api.Server.Routes) on that registry, as the
//	                                                   operator; prints "<status> <code>" ("-" when
//	                                                   the answer carries no error code) and, on a
//	                                                   second line, the error's message
//	harness-schema slot-pool <dsn> <salt> <size>       the portal's boot bake of the slot pool
//	                                                   (InitializeSlotPool); prints the slots it wrote
//	harness-schema start-fills <dsn>                   the portal's start fills (RunStartFills); prints
//	                                                   the rows they wrote
//	harness-schema rerender <dsn> <config> <storage>   the portal's periodic router config render
//	                                                   (api.KeepACLRendered), every second for 2.5 s
//	harness-schema claim <dsn> <system>                the portal's slot claim (AllocateSlot); prints
//	                                                   the claimed slot's idx
//	harness-schema leaf <dsn> <slot id> <days>         a leaf minted now for the slot's current
//	                                                   generation, valid for <days> (RecordSlotLeaf)
//	harness-schema revoke <dsn> <slot id>              the portal's free of a slot (RevokeSlot)
package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/api"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/web"
)

// operatorKey is the operator API key of the portal call serves, in this
// process only.
const operatorKey = "partition-harness-operator-key-not-secret"

// call serves one request through the portal's routes and prints its answer.
func call(dsn, method, path, body string) {
	reg, err := registry.Open(dsn)
	if err != nil {
		fail("%v", err)
	}
	defer func() { _ = reg.Close() }()
	static, err := fs.Sub(web.Static, "static")
	if err != nil {
		fail("static: %v", err)
	}
	srv := api.New(&config.Config{OperatorAPIKey: operatorKey}, reg, nil, nil, nil, nil, nil, static)
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+operatorKey)
	if body != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	rec := httptest.NewRecorder()
	srv.Routes().ServeHTTP(rec, req)
	var answer struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
		} `json:"error"`
	}
	_ = json.Unmarshal(rec.Body.Bytes(), &answer)
	code := answer.Error.Code
	if code == "" {
		code = "-"
	}
	fmt.Printf("%d %s\n%s\n", rec.Code, code, answer.Error.Message)
	if rec.Code >= http.StatusInternalServerError {
		fmt.Fprintf(os.Stderr, "harness-schema: %s %s answered %d: %s\n", method, path, rec.Code, rec.Body.String())
	}
}

func fail(format string, a ...any) {
	fmt.Fprintf(os.Stderr, "harness-schema: "+format+"\n", a...)
	os.Exit(1)
}

func open(dsn string) *registry.Registry {
	reg, err := registry.Open(dsn)
	if err != nil {
		fail("%v", err)
	}
	return reg
}

func main() {
	switch {
	case len(os.Args) == 2:
		reg, err := registry.MigrateAndOpen(os.Args[1])
		if err != nil {
			fail("%v", err)
		}
		if err := reg.Close(); err != nil {
			fail("close: %v", err)
		}
	case len(os.Args) == 5 && os.Args[1] == "render":
		reg, err := registry.Open(os.Args[2])
		if err != nil {
			fail("%v", err)
		}
		defer func() { _ = reg.Close() }()
		ctx := context.Background()
		prefixes, err := reg.ApprovedVendorPrefixes(ctx)
		if err != nil {
			fail("approved orgs: %v", err)
		}
		r := &acl.Renderer{ConfigPath: os.Args[3], StorageDirPrefix: os.Args[4], ReloadFake: true}
		if err := r.Render(ctx, prefixes); err != nil {
			fail("render: %v", err)
		}
	case len(os.Args) == 6 && os.Args[1] == "multipub":
		reg := openExisting(os.Args[2])
		defer func() { _ = reg.Close() }()
		st, err := reg.CreateMultipubTopic(context.Background(), os.Args[3], os.Args[4], "", os.Args[5], false)
		if err != nil {
			fail("multipub: %v", err)
		}
		fmt.Println(st.PoolHandle, st.TopicID)
	case len(os.Args) == 5 && os.Args[1] == "govern-first-member":
		reg := openExisting(os.Args[2])
		defer func() { _ = reg.Close() }()
		g := &registry.GovernAdmin{Org: os.Args[3], IdentityID: os.Args[4], NominatedBy: registry.SystemNominator + "govern-first-member"}
		err := reg.NominateGovernAdmin(context.Background(), g)
		switch {
		case errors.Is(err, registry.ErrGovernAdminExists):
			fmt.Println("exists")
		case err != nil:
			fail("govern-first-member: %v", err)
		default:
			fmt.Println(g.ID)
		}
	case len(os.Args) == 8 && os.Args[1] == "schema-upload":
		reg := openExisting(os.Args[2])
		defer func() { _ = reg.Close() }()
		ctx := context.Background()
		t, err := reg.GetTopicByVendorKey(ctx, os.Args[3], os.Args[4])
		if err != nil {
			fail("schema-upload: topic %s: %v", os.Args[4], err)
		}
		body := []byte(os.Args[6])
		sum := sha256.Sum256(body)
		id, err := reg.InsertSchema(ctx, &registry.TopicSchema{
			TopicID: t.ID, Version: os.Args[5], Compatibility: "none", Format: "xsd",
			FilePath: fmt.Sprintf("%d/%s.xsd", t.ID, os.Args[5]), SizeBytes: int64(len(body)),
			SHA256: hex.EncodeToString(sum[:]), UploadedBy: os.Args[7], Content: body,
		})
		if err != nil {
			fmt.Println("refused:", err)
			return
		}
		fmt.Println(id)
	case (len(os.Args) == 5 || len(os.Args) == 6) && os.Args[1] == "call":
		body := ""
		if len(os.Args) == 6 {
			body = os.Args[5]
		}
		call(os.Args[2], os.Args[3], os.Args[4], body)
	case len(os.Args) == 5 && os.Args[1] == "slot-pool":
		size, err := strconv.Atoi(os.Args[4])
		if err != nil {
			fail("size: %v", err)
		}
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		n, err := reg.InitializeSlotPool(context.Background(), os.Args[3], size)
		if err != nil {
			fail("slot pool: %v", err)
		}
		fmt.Println(n)
	case len(os.Args) == 3 && os.Args[1] == "start-fills":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		n, err := reg.RunStartFills(context.Background())
		if err != nil {
			fail("start fills: %v", err)
		}
		fmt.Printf("labels=%d grants=%d stamps=%d\n", n.Labels, n.Grants, n.Stamps)
	case len(os.Args) == 5 && os.Args[1] == "rerender":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		ctx, cancel := context.WithTimeout(context.Background(), 2500*time.Millisecond)
		defer cancel()
		api.KeepACLRendered(ctx, reg, &acl.Renderer{ConfigPath: os.Args[3], StorageDirPrefix: os.Args[4], ReloadFake: true}, time.Second)
	case len(os.Args) == 4 && os.Args[1] == "claim":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		s, err := reg.AllocateSlot(context.Background(), os.Args[3])
		if err != nil {
			fail("claim: %v", err)
		}
		fmt.Println(s.Idx)
	case len(os.Args) == 5 && os.Args[1] == "leaf":
		days, err := strconv.Atoi(os.Args[4])
		if err != nil {
			fail("days: %v", err)
		}
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		ctx := context.Background()
		s, err := reg.SlotByID(ctx, os.Args[3])
		if err != nil {
			fail("leaf: %v", err)
		}
		now := time.Now().Unix()
		if err := reg.RecordSlotLeaf(ctx, registry.SlotLeaf{
			SlotID: s.SlotID, Generation: s.Generation, Serial: fmt.Sprintf("%x", now),
			NotBefore: now, NotAfter: now + int64(days)*86400, IssuedAt: now,
		}); err != nil {
			fail("leaf: %v", err)
		}
	case len(os.Args) == 4 && os.Args[1] == "revoke":
		reg := open(os.Args[2])
		defer func() { _ = reg.Close() }()
		if err := reg.RevokeSlot(context.Background(), os.Args[3]); err != nil {
			fail("revoke: %v", err)
		}
	default:
		fmt.Fprintln(os.Stderr, "usage: harness-schema <postgres dsn>\n       harness-schema render <postgres dsn> <config path> <storage dir>\n"+
			"       harness-schema slot-pool <postgres dsn> <salt> <size>\n       harness-schema start-fills <postgres dsn>\n"+
			"       harness-schema rerender <postgres dsn> <config path> <storage dir>\n"+
			"       harness-schema claim <postgres dsn> <system>\n       harness-schema leaf <postgres dsn> <slot id> <days>\n"+
			"       harness-schema revoke <postgres dsn> <slot id>\n"+
			"       harness-schema multipub <postgres dsn> <org> <display name> <created by>\n"+
			"       harness-schema govern-first-member <postgres dsn> <org> <identity>\n"+
			"       harness-schema schema-upload <postgres dsn> <org> <key pattern> <version> <bytes> <uploaded by>\n"+
			"       harness-schema call <postgres dsn> <method> <path> [json body]")
		os.Exit(2)
	}
}

// openExisting connects to a registry the harness has already migrated and
// changes nothing on the way in, so a scenario's write is the subcommand's alone.
func openExisting(dsn string) *registry.Registry {
	reg, err := registry.OpenExisting(dsn)
	if err != nil {
		fail("%v", err)
	}
	return reg
}

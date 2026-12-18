package api_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// auditActorRequest sends one request as bearer, with X-Goat-Operator-Actor
// set to delegate when delegate is not empty, and returns the status.
func auditActorRequest(t *testing.T, method, url, bearer, delegate, body string) int {
	t.Helper()
	var rd *strings.Reader
	if body != "" {
		rd = strings.NewReader(body)
	} else {
		rd = strings.NewReader("")
	}
	req, err := http.NewRequest(method, url, rd)
	if err != nil {
		t.Fatalf("new req: %v", err)
	}
	req.Header.Set("Authorization", "Bearer "+bearer)
	if body != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	if delegate != "" {
		req.Header.Set("X-Goat-Operator-Actor", delegate)
	}
	resp, err := (&http.Client{}).Do(req)
	if err != nil {
		t.Fatalf("%s %s: %v", method, url, err)
	}
	defer func() { _ = resp.Body.Close() }()
	return resp.StatusCode
}

// lastAudit returns the newest audit row of exactly this action.
func lastAudit(t *testing.T, reg *registry.Registry, action string) registry.AuditEvent {
	t.Helper()
	events, err := reg.AuditEvents(t.Context(), action, 50)
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range events {
		if e.Action == action {
			return e
		}
	}
	t.Fatalf("no audit row with action %q", action)
	return registry.AuditEvent{}
}

func auditCount(t *testing.T, reg *registry.Registry) int {
	t.Helper()
	events, err := reg.AuditEvents(t.Context(), "", 1000)
	if err != nil {
		t.Fatal(err)
	}
	return len(events)
}

// An operator may change any vendor's topics, so the audit row of such a
// change must name the operator who made it. Before, every topic row took the
// vendor from the URL as its actor: an operator's create, update, retire or
// purge was recorded as the vendor's own act, and a schema upload or a code
// example by any operator as the shared "operator".
func TestTopicAudit_NamesTheCallerNotTheVendorActedOn(t *testing.T) {
	ts, reg, _ := newTestServerWith(t, func(c *config.Config) {
		c.OperatorAPIKeys = map[string]string{"alice-op": "alice-key", "bob-op": "bob-key"}
	})
	c := &http.Client{}
	onboard := func(prefix string) string {
		resp := doJSON(t, c, "POST", ts.URL+"/api/vendors", "dev-operator-key",
			map[string]any{"prefix": prefix, "display_name": prefix, "auto_approve": true})
		if resp.StatusCode != http.StatusCreated {
			t.Fatalf("register %s: %d %s", prefix, resp.StatusCode, mustReadBody(t, resp))
		}
		key, _ := mustReadJSON(t, resp)["api_key"].(string)
		if key == "" {
			t.Fatalf("register %s: no api_key", prefix)
		}
		return key
	}
	communityKey := onboard("community")
	acmeKey := onboard("acme")
	topics := ts.URL + "/api/vendors/community/topics"
	wantDetails := registry.TopicAuditDetails("community")

	check := func(step, action, wantActor, wantTarget string) {
		t.Helper()
		e := lastAudit(t, reg, action)
		if e.Actor != wantActor {
			t.Errorf("%s: %s row actor = %q, want %q", step, action, e.Actor, wantActor)
		}
		if wantTarget != "" && e.Target != wantTarget {
			t.Errorf("%s: %s row target = %q, want %q", step, action, e.Target, wantTarget)
		}
		if strings.HasPrefix(action, "topic-") && action != "topic-bulk-import" && e.Details != wantDetails {
			t.Errorf("%s: %s row details = %q, want %q (the vendor the topic belongs to)", step, action, e.Details, wantDetails)
		}
	}
	topicID := func(key string) string {
		t.Helper()
		resp := doJSON(t, c, "GET", topics, "dev-operator-key", nil)
		list, _ := mustReadJSON(t, resp)["topics"].([]any)
		for _, x := range list {
			m, _ := x.(map[string]any)
			if m["key_pattern"] == key {
				id, _ := m["id"].(float64)
				return itoa(int64(id))
			}
		}
		t.Fatalf("topic %q not listed", key)
		return ""
	}

	// A named operator, sending another operator's name in the delegation
	// header: every row is hers.
	const k1 = "community/sys/alpha/v1"
	if s := auditActorRequest(t, "POST", topics, "alice-key", "bob-op", `{"key_pattern":"`+k1+`","format":"json"}`); s != http.StatusCreated {
		t.Fatalf("operator create: %d", s)
	}
	check("operator create", "topic-create", "alice-op", k1)
	id1 := topicID(k1)
	if s := auditActorRequest(t, "PATCH", topics+"/"+id1, "alice-key", "bob-op", `{"description":"changed"}`); s != http.StatusOK {
		t.Fatalf("operator update: %d", s)
	}
	check("operator update", "topic-update", "alice-op", k1)
	if s := auditActorRequest(t, "PUT", topics+"/"+id1+"/examples/rust", "alice-key", "", `{"code":"fn main() {}"}`); s != http.StatusOK && s != http.StatusCreated {
		t.Fatalf("operator code example: %d", s)
	}
	check("operator code example", "code-example-upsert", "alice-op", k1)
	if s := auditActorRequest(t, "DELETE", topics+"/"+id1+"/examples/rust", "alice-key", "", ""); s != http.StatusNoContent {
		t.Fatalf("operator code example delete: %d", s)
	}
	check("operator code example delete", "code-example-delete", "alice-op", k1)
	if s := auditActorRequest(t, "DELETE", topics+"/"+id1, "alice-key", "", ""); s != http.StatusNoContent {
		t.Fatalf("operator retire: %d", s)
	}
	check("operator retire", "topic-retire", "alice-op", k1)
	if s := auditActorRequest(t, "DELETE", topics+"/"+id1+"?purge=true", "bob-key", "alice-op", ""); s != http.StatusNoContent {
		t.Fatalf("operator purge: %d", s)
	}
	check("operator purge", "topic-delete", "bob-op", k1)
	if s := auditActorRequest(t, "POST", topics+"/import", "alice-key", "",
		`{"vendor":"community","topics":[{"key_pattern":"community/sys/bulk/v1","format":"json"}]}`); s != http.StatusOK {
		t.Fatalf("operator import: %d", s)
	}
	check("operator import", "topic-bulk-import", "alice-op", "community")

	// The shared service key names the person through the delegation header,
	// as at every other mutation.
	const k2 = "community/sys/beta/v1"
	if s := auditActorRequest(t, "POST", topics, "dev-operator-key", "carol", `{"key_pattern":"`+k2+`","format":"json"}`); s != http.StatusCreated {
		t.Fatalf("service-key create: %d", s)
	}
	check("service key with a delegated person", "topic-create", "carol", k2)

	// The vendor's own bearer is recorded as the vendor, and cannot name an
	// operator through the header.
	const k3 = "community/sys/gamma/v1"
	if s := auditActorRequest(t, "POST", topics, communityKey, "alice-op", `{"key_pattern":"`+k3+`","format":"json"}`); s != http.StatusCreated {
		t.Fatalf("vendor create: %d", s)
	}
	check("vendor create", "topic-create", "community", k3)
	id3 := topicID(k3)
	if s := auditActorRequest(t, "PATCH", topics+"/"+id3, communityKey, "", `{"description":"mine"}`); s != http.StatusOK {
		t.Fatalf("vendor update: %d", s)
	}
	check("vendor update", "topic-update", "community", k3)
	if s := auditActorRequest(t, "DELETE", topics+"/"+id3, communityKey, "", ""); s != http.StatusNoContent {
		t.Fatalf("vendor retire: %d", s)
	}
	check("vendor retire", "topic-retire", "community", k3)

	// Another vendor is refused and leaves no row.
	before := auditCount(t, reg)
	if s := auditActorRequest(t, "POST", topics, acmeKey, "", `{"key_pattern":"community/sys/delta/v1","format":"json"}`); s != http.StatusForbidden {
		t.Fatalf("other vendor create: %d, want 403", s)
	}
	if after := auditCount(t, reg); after != before {
		t.Errorf("a refused create left %d audit row(s)", after-before)
	}

	// The vendor's activity view still shows what operators did to its topics.
	rows, err := reg.ListVendorAuditEvents(t.Context(), "community", 500)
	if err != nil {
		t.Fatal(err)
	}
	seen := map[string]bool{}
	for _, r := range rows {
		seen[r.Actor+" "+r.Action+" "+r.Target] = true
	}
	for _, want := range []string{
		"alice-op topic-create " + k1, "alice-op topic-update " + k1, "alice-op topic-retire " + k1,
		"bob-op topic-delete " + k1, "carol topic-create " + k2, "community topic-create " + k3,
		"alice-op topic-bulk-import community",
	} {
		if !seen[want] {
			t.Errorf("community's audit events lack %q", want)
		}
	}
	others, err := reg.ListVendorAuditEvents(t.Context(), "acme", 500)
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range others {
		if strings.HasPrefix(r.Action, "topic-") {
			t.Errorf("acme's audit events hold a row about another vendor's topic: %+v", r)
		}
	}
}

// A trashgoat spec change names the operator who made it, not the shared label.
func TestTrashgoatAudit_NamesTheOperator(t *testing.T) {
	ts, reg, _ := newTestServerWith(t, func(c *config.Config) {
		c.OperatorAPIKeys = map[string]string{"alice-op": "alice-key"}
	})
	body := `{"slug":"audit-actor","description":"x","topic_pattern":"trashgoat/audit-actor/v1",` +
		`"payload_spec":` + sampleBytesPayload + `,"cadence_spec":` + sampleOneshot + `}`
	if s := auditActorRequest(t, "POST", ts.URL+"/api/admin/trashgoat/specs", "alice-key", "", body); s != http.StatusCreated {
		t.Fatalf("create spec: %d", s)
	}
	if e := lastAudit(t, reg, "trashgoat-spec-create"); e.Actor != "alice-op" {
		t.Errorf("trashgoat-spec-create actor = %q, want alice-op", e.Actor)
	}
}

// A schema uploaded by an operator names that operator, not the shared label.
func TestSchemaUploadAudit_NamesTheOperator(t *testing.T) {
	ts, reg, _ := newTestServerWith(t, func(c *config.Config) {
		c.OperatorAPIKeys = map[string]string{"alice-op": "alice-key"}
	})
	c := &http.Client{}
	vendorKey, topicID, keyPattern := registerVendorAndTopic(t, ts.URL, c)
	url := ts.URL + "/api/vendors/caracal/topics/" + itoa(topicID) + "/schemas"
	for _, up := range []struct{ bearer, version, wantActor string }{
		{"alice-key", "v1", "alice-op"},
		{vendorKey, "v2", "caracal"},
	} {
		body, ctype := uploadSchemaForm(t, validTrackFDSBytes(t, ""), up.version, "backward", "protobuf-fds")
		resp := doUpload(t, c, url, up.bearer, body, ctype)
		if resp.StatusCode != http.StatusCreated {
			t.Fatalf("upload %s: %d %s", up.version, resp.StatusCode, mustReadBody(t, resp))
		}
		_ = resp.Body.Close()
		if e := lastAudit(t, reg, "schema-upload"); e.Actor != up.wantActor || e.Target != keyPattern {
			t.Errorf("schema-upload %s: actor=%q target=%q, want %q on %q", up.version, e.Actor, e.Target, up.wantActor, keyPattern)
		}
	}
}

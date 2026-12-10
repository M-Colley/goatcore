package api_test

import (
	"net/http"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/api"
)

// Two collections of one slot at one site at the same moment hand out at most
// one credential, and the one handed out works: the second request neither
// rotates the key after the first nor spends the collection.
func TestCollect_ConcurrentRequestsHandOutOneWorkingCredential(t *testing.T) {
	dir := t.TempDir()
	ts, reg := newSlotPoolServer(t, filepath.Join(dir, "config.json5"))
	c := &http.Client{}
	anchor := seedUncollectedSlot(t, reg, "isr-pair-det", collectorIdentity)
	// Widen the window between the rotation and the collection stamp.
	t.Cleanup(api.SetCollectRotatedHook(func() { time.Sleep(300 * time.Millisecond) }))

	type result struct {
		code int
		key  string
	}
	results := make([]result, 2)
	var wg sync.WaitGroup
	for i := range results {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			resp := doJSON(t, c, "POST", ts.URL+"/api/orgs/collect", "dev-operator-key",
				map[string]any{"identity_id": collectorIdentity})
			results[i].code = resp.StatusCode
			if resp.StatusCode == http.StatusCreated {
				results[i].key, _ = mustReadJSON(t, resp)["api_key"].(string)
			} else {
				_ = resp.Body.Close()
			}
		}(i)
	}
	wg.Wait()
	created := 0
	for _, r := range results {
		switch r.code {
		case http.StatusCreated:
			created++
			who := doJSON(t, c, "GET", ts.URL+"/api/whoami", r.key, nil)
			if who.StatusCode != http.StatusOK {
				t.Fatalf("the credential handed out does not authenticate: whoami %d", who.StatusCode)
			}
			if got, _ := mustReadJSON(t, who)["vendor"].(string); got != anchor {
				t.Fatalf("handed-out key resolves to %q, want %q", got, anchor)
			}
		case http.StatusConflict:
		default:
			t.Fatalf("collect status %d, want 201 or 409", r.code)
		}
	}
	if created != 1 {
		t.Fatalf("%d credentials handed out, want exactly 1 (%+v)", created, results)
	}
}

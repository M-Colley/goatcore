package siteid

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestRefuseWritesAwayFromHub(t *testing.T) {
	reached := 0
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		reached++
		w.WriteHeader(http.StatusNoContent)
	})
	do := func(id Identity, method string) *httptest.ResponseRecorder {
		rr := httptest.NewRecorder()
		RefuseWritesAwayFromHub(id, next).ServeHTTP(rr, httptest.NewRequest(method, "/api/orgs", nil))
		return rr
	}
	writes := []string{http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete}

	// Single-site and the hub: every request reaches the portal.
	for _, id := range []Identity{{}, {Site: "site_a", Hub: "site_a"}} {
		for _, m := range append([]string{http.MethodGet}, writes...) {
			if rr := do(id, m); rr.Code != http.StatusNoContent {
				t.Fatalf("%+v %s = %d, want it to reach the portal", id, m, rr.Code)
			}
		}
	}
	// Any other site: reads pass, every write is refused before the handler.
	other := Identity{Site: "site_b", Hub: "site_a"}
	reached = 0
	for _, m := range []string{http.MethodGet, http.MethodHead, http.MethodOptions} {
		if rr := do(other, m); rr.Code != http.StatusNoContent {
			t.Fatalf("site_b %s = %d, want it to reach the portal", m, rr.Code)
		}
	}
	if reached != 3 {
		t.Fatalf("reads reached the portal %d times, want 3", reached)
	}
	for _, m := range writes {
		rr := do(other, m)
		if rr.Code != http.StatusConflict || !strings.Contains(rr.Body.String(), CodeWriteClassClosed) || !strings.Contains(rr.Body.String(), "site_b") {
			t.Fatalf("site_b %s = %d %s; want 409 %s", m, rr.Code, rr.Body.String(), CodeWriteClassClosed)
		}
	}
	if reached != 3 {
		t.Fatalf("a refused write reached the portal (%d handler calls)", reached)
	}
}

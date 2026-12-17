package kratos

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"
)

// LastSessionByIdentity reads every session of a list longer than one page from
// a server that pages and expands as Kratos v1.3.1 does: page and per_page are
// ignored, 250 rows is the default page, and the identity is null unless
// expanded.
func TestLastSessionByIdentityReadsEveryPage(t *testing.T) {
	const sessions, people = 1300, 600
	start := time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		size := 250
		if n, err := strconv.Atoi(q.Get("page_size")); err == nil {
			size = min(n, 1000)
		}
		from, _ := strconv.Atoi(q.Get("page_token"))
		rows := []map[string]any{}
		for i := from; i < sessions && len(rows) < size; i++ {
			row := map[string]any{"id": fmt.Sprintf("s%d", i), "active": true, "identity": nil,
				"issued_at": start.Add(time.Duration(i) * time.Minute)}
			if q.Get("expand") == "identity" {
				row["identity"] = map[string]any{"id": fmt.Sprintf("p%d", i%people)}
			}
			rows = append(rows, row)
		}
		if next := from + len(rows); next < sessions {
			w.Header().Set("Link", fmt.Sprintf(`</admin/sessions?page_token=%d>; rel="next"`, next))
		}
		_ = json.NewEncoder(w).Encode(rows)
	}))
	defer srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	got, err := NewClient(srv.URL).LastSessionByIdentity(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != people {
		t.Fatalf("%d identities, want %d", len(got), people)
	}
	// p0 has sessions 0, 600 and 1200; the newest is on the second page.
	if want := start.Add(1200 * time.Minute); !got["p0"].Equal(want) {
		t.Fatalf("p0 last session %s, want %s", got["p0"], want)
	}
}

// A list that always links to a further page ends with an error.
func TestListActiveSessionsStopsWhenThereIsNoLastPage(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls++
		w.Header().Set("Link", fmt.Sprintf(`</admin/sessions?page_token=t%d>; rel="next"`, calls))
		_, _ = w.Write([]byte(`[]`))
	}))
	defer srv.Close()
	if _, err := NewClient(srv.URL).ListActiveSessions(context.Background()); err == nil || calls != sessionListMaxPages {
		t.Fatalf("stopped after %d calls with %v", calls, err)
	}
}

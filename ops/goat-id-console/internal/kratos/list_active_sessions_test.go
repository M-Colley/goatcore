package kratos

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// sessionPages answers GET /admin/sessions with one body per page token.
func sessionPages(t *testing.T, pages map[string]string, next map[string]string) *Client {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if q.Get("active") != "true" || q.Get("page_size") != "1000" || q.Has("page") || q.Has("per_page") {
			t.Errorf("query %s", r.URL.RawQuery)
		}
		token := q.Get("page_token")
		link := `</admin/sessions?active=true&page_size=1000&page_token=Zmlyc3Q>; rel="first"`
		if n := next[token]; n != "" {
			link += `,</admin/sessions?active=true&page_size=1000&page_token=` + n + `>; rel="next"`
		}
		w.Header().Set("Link", link)
		body, ok := pages[token]
		if !ok {
			http.Error(w, "down", http.StatusInternalServerError)
			return
		}
		_, _ = w.Write([]byte(body))
	}))
	t.Cleanup(srv.Close)
	return NewClient(srv.URL)
}

func ids(sessions []Session) string {
	var out []string
	for _, s := range sessions {
		out = append(out, s.ID)
	}
	return strings.Join(out, ",")
}

// The list follows the Link header to the last page, whatever a page's length.
func TestListActiveSessionsFollowsThePageToken(t *testing.T) {
	c := sessionPages(t, map[string]string{"": `[{"id":"a","identity":null},{"id":"b"}]`, "dG9r+1": `[]`, "dG9rMg": `[{"id":"c"}]`},
		map[string]string{"": "dG9r%2B1", "dG9r+1": "dG9rMg"})
	got, err := c.ListActiveSessions(context.Background())
	if err != nil || ids(got) != "a,b,c" {
		t.Fatalf("%s (%v)", ids(got), err)
	}
}

// A page that cannot be read is an error, with the sessions read before it.
func TestListActiveSessionsReportsAPageItCouldNotRead(t *testing.T) {
	c := sessionPages(t, map[string]string{"": `[{"id":"a"}]`}, map[string]string{"": "dG9rMQ"})
	if got, err := c.ListActiveSessions(context.Background()); err == nil || ids(got) != "a" {
		t.Fatalf("%s (%v)", ids(got), err)
	}
}

// A next link to the page just read is an error, not an endless loop.
func TestListActiveSessionsStopsOnARepeatedToken(t *testing.T) {
	c := sessionPages(t, map[string]string{"": `[{"id":"a"}]`, "dG9rMQ": `[{"id":"b"}]`}, map[string]string{"": "dG9rMQ", "dG9rMQ": "dG9rMQ"})
	if _, err := c.ListActiveSessions(context.Background()); err == nil {
		t.Fatal("no error")
	}
}

package api_test

import (
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
)

// orgWithTopics registers org zgr with one topic per key and returns the
// server, the org's API key and the topics' ids.
func orgWithTopics(t *testing.T, keys ...string) (*httptest.Server, string, []int64) {
	t.Helper()
	ts := newTestServer(t)
	resp := doJSON(t, http.DefaultClient, "POST", ts.URL+"/api/vendors", "dev-operator-key",
		map[string]any{"prefix": "zgr", "auto_approve": true})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("register org: status %d", resp.StatusCode)
	}
	apiKey, _ := mustReadJSON(t, resp)["api_key"].(string)
	var ids []int64
	for _, key := range keys {
		r := doJSON(t, http.DefaultClient, "POST", ts.URL+"/api/orgs/zgr/topics", apiKey,
			map[string]any{"key_pattern": key, "format": "json"})
		if r.StatusCode != http.StatusCreated {
			t.Fatalf("create %s: status %d", key, r.StatusCode)
		}
		id, _ := mustReadJSON(t, r)["id"].(float64)
		ids = append(ids, int64(id))
	}
	return ts, apiKey, ids
}

// listedKeys returns the keys GET /api/orgs/zgr/topics lists with query.
func listedKeys(t *testing.T, ts *httptest.Server, apiKey, query string) []string {
	t.Helper()
	r := doJSON(t, http.DefaultClient, "GET", ts.URL+"/api/orgs/zgr/topics"+query, apiKey, nil)
	if r.StatusCode != http.StatusOK {
		t.Fatalf("list %q: status %d", query, r.StatusCode)
	}
	rows, _ := mustReadJSON(t, r)["topics"].([]any)
	keys := []string{}
	for _, row := range rows {
		key, _ := row.(map[string]any)["key_pattern"].(string)
		keys = append(keys, key)
	}
	return keys
}

func TestTopicListRetired(t *testing.T) {
	const live, retired = "zgr/radar1/live", "zgr/radar1/retired"
	ts, apiKey, ids := orgWithTopics(t, live, retired)
	r := doJSON(t, http.DefaultClient, "DELETE", ts.URL+"/api/orgs/zgr/topics/"+i64s(ids[1]), apiKey, nil)
	if r.StatusCode != http.StatusNoContent {
		t.Fatalf("retire: status %d", r.StatusCode)
	}

	for query, want := range map[string][]string{
		"":               {live},
		"?retired=false": {live},
		"?retired=true":  {live, retired},
	} {
		if got := listedKeys(t, ts, apiKey, query); !slices.Equal(got, want) {
			t.Errorf("list %q = %v, want %v", query, got, want)
		}
	}
}

// Only ?purge=true removes a topic. Any other query retires it, so the key
// stays taken.
func TestTopicDeleteUnknownQueryDoesNotPurge(t *testing.T) {
	for _, query := range []string{"?hard=true", "?purge=1", "?purge="} {
		t.Run(query, func(t *testing.T) {
			const key = "zgr/radar1/status"
			ts, apiKey, ids := orgWithTopics(t, key)
			r := doJSON(t, http.DefaultClient, "DELETE",
				ts.URL+"/api/orgs/zgr/topics/"+i64s(ids[0])+query, apiKey, nil)
			if r.StatusCode != http.StatusNoContent {
				t.Fatalf("delete: status %d", r.StatusCode)
			}
			if got := listedKeys(t, ts, apiKey, "?retired=true"); !slices.Equal(got, []string{key}) {
				t.Errorf("topics after the delete = %v, want the retired %s", got, key)
			}
			r = doJSON(t, http.DefaultClient, "POST", ts.URL+"/api/orgs/zgr/topics", apiKey,
				map[string]any{"key_pattern": key, "format": "json"})
			if r.StatusCode != http.StatusConflict {
				t.Errorf("register the key again: status %d, want 409", r.StatusCode)
			}
		})
	}
}

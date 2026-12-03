package siteid

import (
	"encoding/json"
	"net/http"
)

// CodeWriteClassClosed is the stable machine token of a write refused because
// its class is not open at this site.
const CodeWriteClassClosed = "write_class_closed"

// RefuseWritesAwayFromHub wraps the portal's handler. Single-site and at the
// hub it changes nothing. At any other site it refuses every request that is
// not a read (GET, HEAD, OPTIONS) with HTTP 409, before the request reaches a
// handler: the portal registry's write classes are not built for two writers
// (docs/design/island-mode-multi-writer.md §3.1, §9.3), so no entry of
// GOAT_ISLAND_WRITE_CLASSES opens a portal write yet.
func RefuseWritesAwayFromHub(id Identity, next http.Handler) http.Handler {
	if id.SingleSite() || id.IsHub() {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodGet, http.MethodHead, http.MethodOptions:
			next.ServeHTTP(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_ = json.NewEncoder(w).Encode(map[string]string{ //nolint:errcheck // response delivery is best-effort
			"error": CodeWriteClassClosed,
			"message": "this portal runs at site " + id.Site + ", which is not the hub (" + id.Hub +
				"): the portal accepts writes only at the hub, because none of its write classes is open at other sites yet",
		})
	})
}

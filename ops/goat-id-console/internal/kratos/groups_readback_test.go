package kratos

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
)

// The revocation guard strips a group whose removal is recorded, while
// Kratos's PATCH response echoes the request: PatchGroups reads the groups
// back and names each one held.
func TestPatchGroupsReadsBackHeldGroups(t *testing.T) {
	const identity = "00000000-0000-4000-8000-000000000001"
	for _, tc := range []struct {
		name       string
		requested  []string
		stored     []interface{}
		storedID   string
		readStatus int
		wantHeld   []string
		wantErr    bool
	}{
		{"every group stored", []string{"OPS", "PLATFORM-ADMIN"}, []interface{}{"OPS", "PLATFORM-ADMIN"}, identity, 200, nil, false},
		{"a removed group held", []string{"OPS", "PLATFORM-ADMIN"}, []interface{}{"OPS"}, identity, 200, []string{"PLATFORM-ADMIN"}, true},
		{"read back another identity", []string{"OPS"}, []interface{}{"OPS"}, "00000000-0000-4000-8000-000000000002", 200, nil, true},
		{"read back unavailable", []string{"OPS"}, []interface{}{"OPS"}, identity, 503, nil, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				switch r.Method {
				case http.MethodPatch:
					_ = json.NewEncoder(w).Encode(map[string]any{"id": identity,
						"metadata_public": map[string]any{"groups": tc.requested}})
				case http.MethodGet:
					w.WriteHeader(tc.readStatus)
					_ = json.NewEncoder(w).Encode(map[string]any{"id": tc.storedID,
						"metadata_public": map[string]any{"groups": tc.stored}})
				default:
					w.WriteHeader(http.StatusMethodNotAllowed)
				}
			}))
			t.Cleanup(srv.Close)
			got, err := NewClient(srv.URL).PatchGroups(t.Context(), identity, tc.requested)
			if (err != nil) != tc.wantErr {
				t.Fatalf("PatchGroups error = %v, want error %v", err, tc.wantErr)
			}
			var held *GroupsHeldError
			if errors.As(err, &held) != (tc.wantHeld != nil) {
				t.Fatalf("held error = %v, want held %v", err, tc.wantHeld)
			}
			// A failed read-back after an accepted patch is unverified, and
			// still returns Kratos's answer so the caller can finish.
			var unverified *GroupsUnverifiedError
			if tc.wantErr && held == nil && (!errors.As(err, &unverified) || got == nil) {
				t.Fatalf("read-back failure = %v (identity %v), want *GroupsUnverifiedError with Kratos's answer", err, got)
			}
			if held == nil {
				return
			}
			if !reflect.DeepEqual(held.Groups, tc.wantHeld) {
				t.Fatalf("held groups = %v, want %v", held.Groups, tc.wantHeld)
			}
			if !strings.Contains(err.Error(), "goat-reinstate-identity --group") {
				t.Fatalf("error does not name the reinstatement step: %v", err)
			}
			if got == nil || !reflect.DeepEqual(got.Groups(), []string{"OPS"}) {
				t.Fatalf("returned identity is not the stored one: %+v", got)
			}
		})
	}
}

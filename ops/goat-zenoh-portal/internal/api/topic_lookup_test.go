package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestTopicLookupDistinguishesRegistryFailureFromMissingTopic(t *testing.T) {
	reg, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = reg.Close() })
	s := &Server{reg: reg}
	cancelled, cancel := context.WithCancel(t.Context())
	cancel()

	for _, endpoint := range []struct {
		name, method, target string
		handler              http.HandlerFunc
	}{
		{"list schemas", http.MethodGet, "/api/orgs/zagros/topics/17/schemas", s.listSchemas},
		{"retire topic", http.MethodDelete, "/api/orgs/zagros/topics/17", s.deleteOrRetireTopic},
		{"delete topic", http.MethodDelete, "/api/orgs/zagros/topics/17?purge=true", s.deleteOrRetireTopic},
	} {
		t.Run(endpoint.name, func(t *testing.T) {
			for _, tc := range []struct {
				ctx          context.Context
				status       int
				code, action string
			}{
				{t.Context(), http.StatusNotFound, "notfound", "review_topic_key"},
				{cancelled, http.StatusInternalServerError, "db", ""},
			} {
				req := httptest.NewRequestWithContext(tc.ctx, endpoint.method, endpoint.target, nil)
				req.SetPathValue("vendor", "zagros")
				req.SetPathValue("id", "17")
				rec := httptest.NewRecorder()
				endpoint.handler.ServeHTTP(rec, req)
				var problem Problem
				if err := json.Unmarshal(rec.Body.Bytes(), &problem); err != nil {
					t.Fatal(err)
				}
				if rec.Code != tc.status || problem.Code != tc.code {
					t.Fatalf("got %d %s, want %d %s", rec.Code, problem.Code, tc.status, tc.code)
				}
				if tc.action == "" {
					if problem.Recovery != nil || problem.Detail != "the registry could not complete the request" {
						t.Errorf("unexpected registry error: %+v", problem)
					}
				} else if problem.Recovery == nil || problem.Recovery.Action != tc.action {
					t.Errorf("missing %s recovery: %+v", tc.action, problem)
				}
			}
		})
	}
}

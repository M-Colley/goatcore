package handlers

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func getMachine(t *testing.T, h http.Handler, path string) machineResp {
	t.Helper()
	req := httptest.NewRequestWithContext(context.Background(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", "Bearer runner-key")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return machineResp{code: rec.Code, body: rec.Body.String()}
}

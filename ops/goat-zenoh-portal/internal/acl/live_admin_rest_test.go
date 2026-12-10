package acl_test

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/acl"
)

// captureLog sends the default slog logger to a buffer for the test.
func captureLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })
	return &buf
}

func liveRenderer(t *testing.T, srvURL string) (*acl.Renderer, string) {
	t.Helper()
	configPath, storageDir := setupFixture(t)
	return &acl.Renderer{
		ConfigPath:       configPath,
		StorageDirPrefix: storageDir,
		ContainerName:    "zenoh-router",
		AdminREST: &acl.AdminRESTClient{
			BaseURL:    srvURL,
			HTTPClient: &http.Client{Timeout: 2 * time.Second},
		},
	}, storageDir
}

func TestRender_LiveAddsTheStorageAtItsVendorDirectory(t *testing.T) {
	logs := captureLog(t)
	f := newFakeRouter("zid001", true)
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	r, storageDir := liveRenderer(t, srv.URL)

	if err := r.Render(context.Background(), []string{"acme"}); err != nil {
		t.Fatalf("render: %v", err)
	}
	raw, ok := f.storages["acme"]
	if !ok {
		t.Fatal("storage was not added live")
	}
	var cfg struct {
		Volume struct {
			Dir string `json:"dir"`
		} `json:"volume"`
	}
	if err := json.Unmarshal(raw, &cfg); err != nil {
		t.Fatal(err)
	}
	if want := filepath.Join(storageDir, "acme"); cfg.Volume.Dir != want {
		t.Fatalf("live storage dir = %q, want %q", cfg.Volume.Dir, want)
	}
	if !strings.Contains(logs.String(), "live storage add succeeded") || strings.Contains(logs.String(), "live storage add failed") {
		t.Fatalf("want the success line only, got:\n%s", logs)
	}
}

func TestRender_LiveAddFailureIsLoggedAndDoesNotFailRender(t *testing.T) {
	logs := captureLog(t)
	f := newFakeRouter("zid001", false) // silent reject
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	r, _ := liveRenderer(t, srv.URL)

	if err := r.Render(context.Background(), []string{"acme"}); err != nil {
		t.Fatalf("render: %v", err)
	}
	if !strings.Contains(logs.String(), "live storage add failed") || strings.Contains(logs.String(), "live storage add succeeded") {
		t.Fatalf("want the failure line only, got:\n%s", logs)
	}
}

func TestRender_BlankVendorIsSkippedAndTheRestAreAdded(t *testing.T) {
	configPath, storageDir := setupFixture(t)
	r := &acl.Renderer{ConfigPath: configPath, StorageDirPrefix: storageDir, ReloadFake: true}
	if err := r.Render(context.Background(), []string{"", "acme"}); err != nil {
		t.Fatalf("render: %v", err)
	}
	body, _ := os.ReadFile(configPath)
	if !strings.Contains(string(body), `"trial-peer-w-acme"`) {
		t.Fatal("a blank entry stopped the vendors after it from being added")
	}
}

func TestRemoveVendor_LiveRemovesTheStorage(t *testing.T) {
	logs := captureLog(t)
	f := newFakeRouter("zid001", true)
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	r, _ := liveRenderer(t, srv.URL)
	if err := r.Render(context.Background(), []string{"acme"}); err != nil {
		t.Fatalf("render: %v", err)
	}
	if err := r.RemoveVendor(context.Background(), "acme"); err != nil {
		t.Fatalf("remove: %v", err)
	}
	if _, ok := f.storages["acme"]; ok {
		t.Fatal("storage still live after RemoveVendor")
	}
	if !strings.Contains(logs.String(), "live storage delete succeeded") || strings.Contains(logs.String(), "live storage delete failed") {
		t.Fatalf("want the delete success line only, got:\n%s", logs)
	}
}

func TestRemoveVendor_LiveRemoveFailureIsLogged(t *testing.T) {
	f := newFakeRouter("zid001", true)
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	r, _ := liveRenderer(t, srv.URL)
	if err := r.Render(context.Background(), []string{"acme"}); err != nil {
		t.Fatalf("render: %v", err)
	}
	f.mu.Lock()
	f.adminWritable = false // the DELETE is silently ignored
	f.mu.Unlock()
	logs := captureLog(t)
	if err := r.RemoveVendor(context.Background(), "acme"); err != nil {
		t.Fatalf("remove: %v", err)
	}
	if !strings.Contains(logs.String(), "live storage delete failed") || strings.Contains(logs.String(), "live storage delete succeeded") {
		t.Fatalf("want the delete failure line only, got:\n%s", logs)
	}
}

func TestAdminREST_ResolveZIDSkipsKeysWithoutAZID(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`[{"key":"not-admin"},{"key":"@//router"},{"key":"@/zid9/router"}]`))
	}))
	defer srv.Close()
	c := &acl.AdminRESTClient{BaseURL: srv.URL}
	zid, err := c.ResolveZID(context.Background())
	if err != nil || zid != "zid9" {
		t.Fatalf("ResolveZID = (%q, %v), want zid9", zid, err)
	}
}

func TestAdminREST_ResolveZIDWithNoUsableKey(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`[{"key":"@/"}]`))
	}))
	defer srv.Close()
	c := &acl.AdminRESTClient{BaseURL: srv.URL}
	if _, err := c.ResolveZID(context.Background()); err == nil || !strings.Contains(err.Error(), "no @/<zid>") {
		t.Fatalf("err = %v, want the no-zid error", err)
	}
}

// A DELETE the router accepts but whose verify GET keeps failing reports the
// GET error, not "still present".
func TestAdminREST_RemoveStorageReportsTheVerifyError(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := strings.TrimLeft(r.URL.Path, "/")
		switch {
		case r.Method == http.MethodGet && path == "@/*/router":
			_, _ = w.Write([]byte(`[{"key":"@/zid1/router"}]`))
		case r.Method == http.MethodDelete:
			w.WriteHeader(http.StatusOK)
		default:
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = w.Write([]byte("status unavailable"))
		}
	}))
	defer srv.Close()
	c := &acl.AdminRESTClient{BaseURL: srv.URL}
	err := c.RemoveStorage(context.Background(), "acme")
	if err == nil || !strings.Contains(err.Error(), "HTTP 500: status unavailable") {
		t.Fatalf("err = %v, want the verify GET's HTTP 500", err)
	}
}

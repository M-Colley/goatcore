// SPDX-License-Identifier: Apache-2.0

package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// The health listener answers the health path and nothing else, and
// `door-admit health` exits 0 only when it answers "ok".
func TestHealthListener(t *testing.T) {
	d := &door{rules: testRules, timeout: 3 * time.Second, maxBody: 1024, log: io.Discard}
	srv := httptest.NewServer(healthOnly(d))
	defer srv.Close()
	addr := strings.TrimPrefix(srv.URL, "http://")

	for path, want := range map[string]int{healthPath: 200, "/": 404, "/door-admit/healthz/x": 404} {
		resp, err := http.Get(srv.URL + path)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != want {
			t.Errorf("GET %s: %d, want %d", path, resp.StatusCode, want)
		}
	}
	if code := health([]string{addr}); code != 0 {
		t.Errorf("health against the listener: exit %d, want 0", code)
	}
	srv.Close()
	if code := health([]string{addr}); code != 1 {
		t.Errorf("health with nothing listening: exit %d, want 1", code)
	}
}

func TestHealthListenFlag(t *testing.T) {
	base := []string{"--upstream", "http://192.0.2.1:80", "--rules", "r", "--tls-cert", "c", "--tls-key", "k", "--tls-bundle", "b"}
	c, err := parseFlags(base)
	if err != nil || c.healthListen != defaultHealthListen {
		t.Errorf("default: %q %v", c.healthListen, err)
	}
	c, err = parseFlags(append([]string{"--health-listen", ""}, base...))
	if err != nil || c.healthListen != "" {
		t.Errorf("off: %q %v", c.healthListen, err)
	}
}

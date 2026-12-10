// SPDX-License-Identifier: Apache-2.0

package main

import (
	"net/http"
	"strings"
	"testing"
)

// With --listen empty there is no mutual-TLS listener and no SVID: door-admit runs on
// a goatnet without SPIRE, plain HTTP to an http upstream.
func TestPlainOnlyNeedsNoSVID(t *testing.T) {
	up, upSrv := newRecorder(t)
	c, err := parseFlags([]string{"--listen", "", "--plain-listen", "127.0.0.1:0",
		"--upstream", upSrv.URL, "--rules", writeRules(t, testRules), "--timeout", "5"})
	if err != nil {
		t.Fatal(err)
	}
	d, srv, plain, err := build(c)
	if err != nil {
		t.Fatal(err)
	}
	if srv != nil || plain == nil {
		t.Fatalf("want the plain listener only: mtls=%v plain=%v", srv != nil, plain != nil)
	}
	d.log = &syncBuffer{}
	addr := serve(t, plain.Handler, c.timeout)

	req, _ := http.NewRequest("GET", "http://"+addr+"/page", nil)
	req.Header.Set("Authorization", admitted)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("admitted request: %d", resp.StatusCode)
	}
	if got := up.take(); len(got) != 1 || got[0].URI != "/page" || got[0].Header.Get("Authorization") != "" {
		t.Errorf("upstream saw %+v", got)
	}
}

func TestListenerFlags(t *testing.T) {
	rules := writeRules(t, testRules)
	for _, c := range []struct {
		name string
		args []string
		want string // "" = accepted
	}{
		{"plain only, http upstream", []string{"--listen", "", "--plain-listen", ":8080", "--upstream", "http://192.0.2.1:80"}, ""},
		{"no listener at all", []string{"--listen", "", "--upstream", "http://192.0.2.1:80"}, "no listener"},
		{"plain only, https upstream needs the SVID", []string{"--listen", "", "--plain-listen", ":8080", "--upstream", "https://192.0.2.1:443"}, "--tls-cert"},
		{"mutual TLS needs the SVID", []string{"--upstream", "http://192.0.2.1:80"}, "--tls-bundle, --tls-cert, --tls-key"},
		{"plain only refuses a client ID it cannot check", []string{"--listen", "", "--plain-listen", ":8080", "--upstream", "http://192.0.2.1:80",
			"--allow-client-id", "spiffe://example.org/oauth2-proxy-ext-a"}, "--allow-client-id needs the mutual-TLS listener"},
		{"plain only, http upstream refuses the SVID flags", []string{"--listen", "", "--plain-listen", ":8080", "--upstream", "http://192.0.2.1:80",
			"--tls-cert", "c.pem", "--tls-key", "k.pem", "--tls-bundle", "b.pem"}, "need the mutual-TLS listener or an https upstream"},
		{"plain only, https upstream takes the SVID flags", []string{"--listen", "", "--plain-listen", ":8080", "--upstream", "https://192.0.2.1:443",
			"--tls-cert", "c.pem", "--tls-key", "k.pem", "--tls-bundle", "b.pem"}, ""},
	} {
		_, err := parseFlags(append(c.args, "--rules", rules))
		switch {
		case c.want == "" && err != nil:
			t.Errorf("%s: %v", c.name, err)
		case c.want != "" && (err == nil || !strings.Contains(err.Error(), c.want)):
			t.Errorf("%s: %v, want %q", c.name, err, c.want)
		}
	}
}

package measure

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
	"sync/atomic"
	"testing"
)

const lookupReply = `{"ip":"192.0.2.10","city":"x","org":"AS64500 Example Networks, Inc."}`

// The public-address lookup goes over HTTPS: the address, ASN and operator it
// returns are reported to the collector as the machine's network.
func TestPublicIPLookupURLIsHTTPS(t *testing.T) {
	u, err := url.Parse(publicIPLookupURL)
	if err != nil || u.Scheme != "https" || u.Host == "" {
		t.Fatalf("publicIPLookupURL = %q, want an https:// URL", publicIPLookupURL)
	}
}

// A plain-HTTP lookup URL is refused without a request.
func TestLookupPublicIPRefusesPlainHTTP(t *testing.T) {
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		hits.Add(1)
		_, _ = w.Write([]byte(lookupReply))
	}))
	defer srv.Close()

	ip, asn, org := lookupPublicIP(context.Background(), srv.URL, srv.Client())
	if ip != "" || asn != "" || org != "" {
		t.Fatalf("plain-HTTP lookup returned %q %q %q, want nothing", ip, asn, org)
	}
	if n := hits.Load(); n != 0 {
		t.Fatalf("plain-HTTP lookup sent %d request(s), want 0", n)
	}
}

// A server whose certificate the trust store does not verify is not believed.
func TestLookupPublicIPRefusesUnverifiedServer(t *testing.T) {
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(lookupReply))
	}))
	defer srv.Close()

	// The client detectPublicIP builds: system trust store, no test CA.
	client := &http.Client{Transport: &http.Transport{}}
	ip, asn, org := lookupPublicIP(context.Background(), srv.URL, client)
	if ip != "" || asn != "" || org != "" {
		t.Fatalf("lookup against an unverified server returned %q %q %q, want nothing", ip, asn, org)
	}
}

// A verified server's reply is parsed into address, ASN and operator.
func TestLookupPublicIPParsesVerifiedReply(t *testing.T) {
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(lookupReply))
	}))
	defer srv.Close()

	ip, asn, org := lookupPublicIP(context.Background(), srv.URL, srv.Client())
	if ip != "192.0.2.10" || asn != "AS64500" || org != "Example Networks, Inc." {
		t.Fatalf("got %q %q %q, want 192.0.2.10 AS64500 \"Example Networks, Inc.\"", ip, asn, org)
	}
}

// SPDX-License-Identifier: Apache-2.0

// The tests of tests/test_door_admit.py, ported one to one, against this program.

package main

import (
	"bytes"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestDecide(t *testing.T) {
	cases := []struct {
		name   string
		claims map[string]any
		ok     bool
		reason string
	}{
		{"org", map[string]any{"aff": map[string]any{"id": "org-alpha-data"}}, true, "organization org-alpha-data"},
		{"group", map[string]any{"aff": map[string]any{"id": "other"}, "groups": []any{"SITE-PLATFORM-ADMIN"}}, true, "group SITE-PLATFORM-ADMIN"},
		{"email case insensitive", map[string]any{"email": "person@example.ORG"}, true, "e-mail allowlist"},
		{"refused and reason", map[string]any{"aff": map[string]any{"id": "other"}, "email": "x@y.z"}, false, "organization other is not admitted"},
		{"no token", map[string]any{}, false, "no sign-in token reached the door"},
	}
	for _, c := range cases {
		ok, reason := decide(c.claims, testAdmit)
		if ok != c.ok || reason != c.reason {
			t.Errorf("%s: got (%v, %q), want (%v, %q)", c.name, ok, reason, c.ok, c.reason)
		}
	}
}

func TestClaimsFrom(t *testing.T) {
	if got := claimString(claimsFrom(jwt(map[string]any{"email": "a@b"})), "email"); got != "a@b" {
		t.Errorf("email: %q", got)
	}
	for _, h := range []string{"Bearer not.a", "", "Basic eDp5",
		// a payload of JSON null, a list or a string is not a claim set
		"Bearer a.bnVsbA.c", "Bearer a.W10.c", "Bearer a.IngiCg.c"} {
		if c := claimsFrom(h); c != nil {
			t.Errorf("%q: got %v, want none", h, c)
		}
	}
}

func TestEndToEnd(t *testing.T) {
	up, upSrv := newRecorder(t)
	_, addr := plainDoor(t, upSrv.URL, 5*time.Second, &syncBuffer{})

	req, _ := http.NewRequest("GET", "http://"+addr+"/", nil)
	req.Header.Set("Authorization", jwt(map[string]any{"aff": map[string]any{"id": "nation-b-air"}}))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	var body bytes.Buffer
	_, _ = body.ReadFrom(resp.Body)
	resp.Body.Close()
	if body.String() != "upstream says hi" {
		t.Errorf("admitted: %d %q", resp.StatusCode, body.String())
	}
	if got := up.take(); len(got) != 1 || got[0].Header.Get("Authorization") != "" {
		t.Errorf("the upstream must get the request without the token: %+v", got)
	}

	req.Header.Set("Authorization", jwt(map[string]any{"aff": map[string]any{"id": "other"}}))
	resp, err = http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 403 {
		t.Errorf("refused: %d", resp.StatusCode)
	}

	out, _ := raw(t, addr, []byte("GET http://evil.example/ HTTP/1.1\r\nHost: x\r\n\r\n"), 5*time.Second)
	if !bytes.Contains(out, []byte(" 400 ")) {
		t.Errorf("absolute-form target: %q", out)
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

var (
	admitted     = jwt(map[string]any{"aff": map[string]any{"id": "nation-b-air"}, "email": "in@example.org"})
	refusedToken = jwt(map[string]any{"aff": map[string]any{"id": "other"}, "email": "out@example.org"})
)

// door starts the check in front of a recording upstream for the request-parsing tests.
func testDoorAt(t *testing.T, timeout time.Duration) (*recorder, string) {
	up, upSrv := newRecorder(t)
	_, addr := plainDoor(t, upSrv.URL, timeout, &syncBuffer{})
	return up, addr
}

func TestChunkedBodyIsNotReadAsASecondRequest(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	inner := "GET /smuggled HTTP/1.1\r\nHost: localhost\r\n\r\n"
	out, open := raw(t, addr, []byte("POST / HTTP/1.1\r\nHost: x\r\nAuthorization: "+admitted+
		"\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"+inner), 3*time.Second)
	if !bytes.HasPrefix(out, []byte("HTTP/1.1 411 ")) || open {
		t.Errorf("want 411 and a closed connection: open=%v %q", open, out)
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestTransferEncodingRefused(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	out, _ := raw(t, addr, []byte("POST / HTTP/1.1\r\nHost: x\r\nAuthorization: "+admitted+
		"\r\nTransfer-Encoding: identity\r\nContent-Length: 2\r\n\r\nab"), 3*time.Second)
	if code := statusOf(out); code < 400 {
		t.Errorf("Transfer-Encoding identity: %q", out)
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestRefusedBodyIsNotReadAsASecondRequest(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	inner := "GET /forged HTTP/1.1\r\nHost: x\r\nAuthorization: " + admitted + "\r\n\r\n"
	out, open := raw(t, addr, []byte("POST / HTTP/1.1\r\nHost: x\r\nAuthorization: "+refusedToken+
		"\r\nContent-Length: "+strconv.Itoa(len(inner))+"\r\n\r\n"+inner), 3*time.Second)
	if !bytes.HasPrefix(out, []byte("HTTP/1.1 403 ")) || bytes.Contains(out, []byte("upstream says hi")) || open {
		t.Errorf("open=%v %q", open, out)
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestHealthzClosesTheConnection(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	inner := "GET /forged HTTP/1.1\r\nHost: x\r\nAuthorization: " + admitted + "\r\n\r\n"
	_, open := raw(t, addr, []byte("POST /door-admit/healthz HTTP/1.1\r\nHost: x\r\nContent-Length: "+
		strconv.Itoa(len(inner))+"\r\n\r\n"+inner), 3*time.Second)
	if open {
		t.Error("the connection stayed open")
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestRefusalPageEscapesTheCaller(t *testing.T) {
	_, addr := testDoorAt(t, 3*time.Second)
	out, _ := raw(t, addr, []byte("GET / HTTP/1.1\r\nHost: x\r\nX-Forwarded-Email: <script>alert(1)</script>\r\n\r\n"), 3*time.Second)
	if !bytes.HasPrefix(out, []byte("HTTP/1.1 403 ")) || bytes.Contains(out, []byte("<script>")) ||
		!bytes.Contains(out, []byte("&lt;script&gt;")) {
		t.Errorf("%q", out)
	}
}

func TestNegativeAndMalformedContentLength(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	for _, v := range []string{"-1", "abc", "\xb2", "99999999999999"} {
		out, open := raw(t, addr, []byte("POST / HTTP/1.1\r\nHost: x\r\nAuthorization: "+admitted+
			"\r\nContent-Length: "+v+"\r\n\r\n"), 3*time.Second)
		if !regexp.MustCompile(`^HTTP/1.1 4(00|13)`).Match(out) || open {
			t.Errorf("%q: open=%v %q", v, open, out)
		}
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestRefusedUploadCanStillReadTheRefusal(t *testing.T) {
	// The caller sends the whole body before it reads. The door reads that body off
	// the socket before it answers, so the 403 arrives instead of a connection reset.
	up, addr := testDoorAt(t, 10*time.Second)
	big := strings.Repeat("x", 2*1024*1024)
	out, open := raw(t, addr, []byte("POST /upload HTTP/1.1\r\nHost: x\r\nAuthorization: "+refusedToken+
		"\r\nContent-Length: "+strconv.Itoa(len(big))+"\r\n\r\n"+big), 10*time.Second)
	if !bytes.HasPrefix(out, []byte("HTTP/1.1 403 ")) || !bytes.Contains(out, []byte("Connection: close")) ||
		!bytes.Contains(out, []byte("</html>")) || open {
		t.Errorf("open=%v %q", open, out[:min(len(out), 200)])
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("forwarded: %+v", got)
	}
}

func TestRefusedBodyThatNeverArrivesDoesNotHoldTheDoor(t *testing.T) {
	// A declared body that is never sent is waited for no longer than the timeout.
	_, addr := testDoorAt(t, time.Second)
	started := time.Now()
	out, open := raw(t, addr, []byte("POST / HTTP/1.1\r\nHost: x\r\nAuthorization: "+refusedToken+
		"\r\nContent-Length: 1000\r\n\r\n"), 10*time.Second)
	if time.Since(started) > 5*time.Second || !bytes.HasPrefix(out, []byte("HTTP/1.1 403 ")) || open {
		t.Errorf("after %v open=%v %q", time.Since(started), open, out)
	}
}

func TestNullPayloadTokenIsRefusedNotACrash(t *testing.T) {
	_, addr := testDoorAt(t, 3*time.Second)
	out, _ := raw(t, addr, []byte("GET / HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer a.bnVsbA.c\r\n\r\n"), 3*time.Second)
	if !bytes.HasPrefix(out, []byte("HTTP/1.1 403 ")) {
		t.Errorf("%q", out)
	}
}

func TestAdmittedPostKeepsRepeatedHeadersAndTheBody(t *testing.T) {
	up, addr := testDoorAt(t, 3*time.Second)
	out, _ := raw(t, addr, []byte("POST /x HTTP/1.1\r\nHost: x\r\nAuthorization: "+admitted+
		"\r\nX-Multi: one\r\nX-Multi: two\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"), 3*time.Second)
	if !bytes.Contains(out, []byte("upstream says hi")) {
		t.Errorf("%q", out)
	}
	got := up.take()
	if len(got) != 1 {
		t.Fatalf("forwarded %d requests", len(got))
	}
	if m := got[0].Header.Values("X-Multi"); len(m) != 2 || m[0] != "one" || m[1] != "two" {
		t.Errorf("X-Multi: %v", m)
	}
	if string(got[0].Body) != "hello" || got[0].Header.Get("Authorization") != "" {
		t.Errorf("body %q auth %q", got[0].Body, got[0].Header.Get("Authorization"))
	}
}

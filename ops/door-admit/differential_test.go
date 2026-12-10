// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"reflect"
	"regexp"
	"strings"
	"testing"
	"time"
)

// TestDifferential sends every request in testdata/recorded-requests.json to
// door_admit.py and to this program, each in front of its own recording upstream,
// and requires the same outcome from both: the status code, whether the connection
// was left open, the request the upstream received (method, target, Host, headers,
// body), the decision line (admitted, reason, who, method, path), and the refusal page.
//
// Two differences are by design, and the test names them rather than skipping them:
//   - Transfer-Encoding other than chunked: Go's server answers 501 before the check
//     runs, where door_admit.py answers 411. Neither forwards it. (Not in the corpus;
//     covered by TestTransferEncodingRefused.)
//   - Claims of the wrong JSON type (groups or e-mail a number, aff.id a list) made
//     door_admit.py raise and drop the connection unanswered; this program refuses
//     with 403. Neither forwards it. See TestDifferentialMalformedClaims.
func TestDifferential(t *testing.T) {
	py, err := exec.LookPath("python3")
	if err != nil {
		t.Fatal("python3 is needed: the differential test runs door_admit.py beside this program")
	}
	var cases []struct{ Name, Raw string }
	b, err := os.ReadFile("testdata/recorded-requests.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &cases); err != nil {
		t.Fatal(err)
	}
	pyDoor := startPythonDoor(t, py)
	goDoor := startGoDoor(t)

	for i, c := range cases {
		reqBytes := expandTokens(latin1(c.Raw))
		pyOut := pyDoor.send(t, reqBytes, i)
		goOut := goDoor.send(t, reqBytes, i)
		if !reflect.DeepEqual(pyOut, goOut) {
			t.Errorf("%s:\n door_admit.py: %s\n Go:            %s", c.Name, pyOut, goOut)
		}
	}
}

// TestDifferentialMalformedClaims: neither door forwards a token whose claims have
// the wrong JSON type; door_admit.py dropped the connection, this program refuses.
func TestDifferentialMalformedClaims(t *testing.T) {
	py, err := exec.LookPath("python3")
	if err != nil {
		t.Fatal("python3 is needed: the differential test runs door_admit.py beside this program")
	}
	pyDoor := startPythonDoor(t, py)
	goDoor := startGoDoor(t)
	for i, claims := range []map[string]any{
		{"groups": 5}, {"email": 5}, {"aff": map[string]any{"id": []string{"org-alpha"}}},
	} {
		req := []byte("GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\nAuthorization: " + jwt(claims) + "\r\n\r\n")
		pyOut := pyDoor.send(t, req, 1000+i)
		goOut := goDoor.send(t, req, 1000+i)
		if len(pyOut.Forwarded) != 0 || len(goOut.Forwarded) != 0 {
			t.Errorf("%v forwarded: door_admit.py %v, Go %v", claims, pyOut.Forwarded, goOut.Forwarded)
		}
		if goOut.Status != 403 {
			t.Errorf("%v: Go answered %d, want 403", claims, goOut.Status)
		}
	}
}

// outcome is what one request did at one door.
type outcome struct {
	Status    int
	LeftOpen  bool
	Forwarded []seen
	Decisions []string
	Page      string
}

func (o outcome) String() string {
	var f []string
	for _, s := range o.Forwarded {
		f = append(f, fmt.Sprintf("%s %s host=%s body=%q headers=%v", s.Method, s.URI, s.Host, s.Body, s.Header))
	}
	page := ""
	if o.Page != "" {
		page = fmt.Sprintf(" page=%d bytes", len(o.Page))
	}
	return fmt.Sprintf("status=%d open=%v forwarded=%v decisions=%v%s", o.Status, o.LeftOpen, f, o.Decisions, page)
}

type testDoor struct {
	addr   string
	up     *recorder
	upHost string
	lines  chan string
}

// send makes one request, then a marker request whose decision line ends this
// request's lines, so the comparison never depends on timing.
func (d *testDoor) send(t *testing.T, req []byte, n int) outcome {
	t.Helper()
	out, open := raw(t, d.addr, req, 3*time.Second)
	marker := fmt.Sprintf("marker-%d@example.org", n)
	raw(t, d.addr, []byte("GET /marker HTTP/1.1\r\nHost: x\r\nConnection: close\r\nAuthorization: "+
		jwt(map[string]any{"email": marker})+"\r\n\r\n"), 3*time.Second)
	var decisions []string
	for {
		select {
		case l := <-d.lines:
			var v struct {
				Admitted *bool
				Reason   string
				Who      string
				Method   string
				Path     string
			}
			if json.Unmarshal([]byte(l), &v) != nil || v.Admitted == nil {
				continue
			}
			if v.Who == marker {
				var fwd []seen
				for _, s := range d.up.take() {
					if s.URI != "/marker" {
						// Each door has its own upstream port.
						s.Host = strings.Replace(s.Host, d.upHost, "<upstream>", 1)
						fwd = append(fwd, s)
					}
				}
				o := outcome{Status: statusOf(out), LeftOpen: open, Forwarded: fwd, Decisions: decisions}
				if o.Status == 403 {
					o.Page = string(out[bytes.Index(out, []byte("\r\n\r\n"))+4:])
				}
				return o
			}
			decisions = append(decisions, fmt.Sprintf("admitted=%v reason=%q who=%q %s %s", *v.Admitted, v.Reason, v.Who, v.Method, v.Path))
		case <-time.After(10 * time.Second):
			t.Fatalf("no decision line for the marker request %d", n)
		}
	}
}

func statusOf(resp []byte) int {
	var code int
	_, _ = fmt.Sscanf(string(resp), "HTTP/1.1 %d", &code)
	return code
}

var tokenRE = regexp.MustCompile(`<<jwt (.*?) jwt>>`)

// expandTokens turns each <<jwt {claims} jwt>> of the corpus into a token whose
// payload is that JSON text, byte for byte; make_corpus.py counts Content-Length
// on the expanded form.
func expandTokens(b []byte) []byte {
	enc := base64.RawURLEncoding.EncodeToString
	return tokenRE.ReplaceAllFunc(b, func(m []byte) []byte {
		claims := tokenRE.FindSubmatch(m)[1]
		return []byte(enc([]byte(`{"alg":"RS256"}`)) + "." + enc(claims) + "." + enc([]byte("sig")))
	})
}

func latin1(s string) []byte {
	b := make([]byte, 0, len(s))
	for _, r := range s {
		b = append(b, byte(r))
	}
	return b
}

func lineChan(r io.Reader) chan string {
	ch := make(chan string, 1024)
	go func() {
		sc := bufio.NewScanner(r)
		for sc.Scan() {
			ch <- sc.Text()
		}
	}()
	return ch
}

func startPythonDoor(t *testing.T, py string) *testDoor {
	t.Helper()
	up, upSrv := newRecorder(t)
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := ln.Addr().String()
	ln.Close()
	cmd := exec.Command(py, "door_admit.py", "--listen", addr, "--upstream", upSrv.URL, "--rules", writeRules(t, testRules))
	stdout, _ := cmd.StdoutPipe()
	cmd.Stderr = io.Discard
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = cmd.Process.Kill(); _ = cmd.Wait() })
	d := &testDoor{addr: addr, up: up, upHost: strings.TrimPrefix(upSrv.URL, "http://"), lines: lineChan(stdout)}
	for i := 0; i < 100; i++ {
		if c, err := net.Dial("tcp", addr); err == nil {
			c.Close()
			return d
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("door_admit.py did not start")
	return nil
}

func startGoDoor(t *testing.T) *testDoor {
	t.Helper()
	up, upSrv := newRecorder(t)
	pr, pw := io.Pipe()
	t.Cleanup(func() { pw.Close() })
	_, addr := plainDoor(t, upSrv.URL, 30*time.Second, pw)
	return &testDoor{addr: addr, up: up, upHost: strings.TrimPrefix(upSrv.URL, "http://"), lines: lineChan(pr)}
}

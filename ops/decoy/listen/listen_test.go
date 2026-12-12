// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"net"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"golang.org/x/crypto/ssh"
)

// The responder key of decoy.py's test seed and the vectors ops/decoy/test_decoy.py checks too.
const testKey = "e31663b242b44fe957b2de08d41a889087495483aa44c9d0b9b3556b732adec0"

var vectors = map[string]string{
	"b32": "Qm7rT2xK9pLw4Z!igz3pk47",
	"hex": "Qm7rT2xK9pLw4Z41b3b7ab9f",
	"ssh": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIEtSuP8ZCtETQgHL1Lyo3taV87AYDjAbvfhkB509bHD", // opsec-allow: synthetic test vector from the test seed
}

func key(t *testing.T) []byte {
	k, err := hex.DecodeString(testKey)
	if err != nil {
		t.Fatal(err)
	}
	return k
}

func TestMarksAndPlantedKeyMatchDecoyPy(t *testing.T) {
	k := key(t)
	for _, v := range []string{vectors["b32"], vectors["hex"]} {
		if !isMarked(k, v) {
			t.Errorf("%s is a mark decoy.py made; the listener does not recognize it", v)
		}
	}
	for _, v := range []string{"Qm7rT2xK9pLw4Z41b3b7ab9e", "hunter2", "", "abcdefgh"} {
		if isMarked(k, v) {
			t.Errorf("%q is not a mark", v)
		}
	}
	pub, _, _, _, err := ssh.ParseAuthorizedKey([]byte(vectors["ssh"]))
	if err != nil {
		t.Fatal(err)
	}
	if !pub.(ssh.CryptoPublicKey).CryptoPublicKey().(ed25519.PublicKey).Equal(plantedKey(k, "svc-ledger")) {
		t.Error("the planted key for svc-ledger differs from decoy.py's")
	}
}

// capture swaps the record writer for a buffer.
func capture(t *testing.T) func() []map[string]any {
	var mu sync.Mutex
	buf := &bytes.Buffer{}
	emitMu.Lock()
	old := emitOut
	emitOut = lockedWriter{&mu, buf}
	emitMu.Unlock()
	t.Cleanup(func() { emitMu.Lock(); emitOut = old; emitMu.Unlock() })
	return func() []map[string]any {
		mu.Lock()
		defer mu.Unlock()
		var out []map[string]any
		for _, line := range strings.Split(strings.TrimSpace(buf.String()), "\n") {
			var m map[string]any
			if json.Unmarshal([]byte(line), &m) == nil && m["event"] == "decoy_touch" {
				out = append(out, m)
			}
		}
		return out
	}
}

type lockedWriter struct {
	mu *sync.Mutex
	w  *bytes.Buffer
}

func (l lockedWriter) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.w.Write(p)
}

func start(t *testing.T, kind string) (string, *state) {
	t.Helper()
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close() })
	cfg, err := loadConfig(func(n string) string {
		return map[string]string{"DECOY_KIND": kind, "GOAT_DECOY_RESPOND_KEY": testKey,
			"DECOY_LISTEN": "127.0.0.1:2222", "DECOY_SSH_BANNER": "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5",
			"DECOY_REPLY_DELAY_MS": "0"}[n]
	})
	if err != nil {
		t.Fatal(err)
	}
	st := newState(kind, cfg.labelCap)
	srv := &server{cfg: cfg, st: st, slots: make(chan struct{}, 4)}
	if kind == "ssh" {
		h, err := newSSH(cfg, st)
		if err != nil {
			t.Fatal(err)
		}
		srv.serve = h.serve
	} else {
		srv.serve = (&pgDecoy{cfg: cfg, st: st}).serve
	}
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			go srv.handle(c)
		}
	}()
	return l.Addr().String(), st
}

func wait(t *testing.T, recs func() []map[string]any, n int) []map[string]any {
	t.Helper()
	for i := 0; i < 100; i++ {
		if r := recs(); len(r) >= n {
			return r
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatalf("expected %d touch records, got %v", n, recs())
	return nil
}

func TestSSHRecordsEveryAttemptAndNeverGrantsASession(t *testing.T) {
	recs := capture(t)
	addr, st := start(t, "ssh")
	k := key(t)
	planted, _ := ssh.NewSignerFromKey(ed25519.NewKeyFromSeed(mac(k, []byte("ssh-key\x00"), []byte("svc-ledger"))))
	other, _ := ssh.NewSignerFromKey(ed25519.NewKeyFromSeed(bytes.Repeat([]byte{7}, 32)))
	_, err := ssh.Dial("tcp", addr, &ssh.ClientConfig{
		User:            "svc-ledger",
		Auth:            []ssh.AuthMethod{ssh.PublicKeys(other, planted), ssh.Password("hunter2"), ssh.Password(vectors["hex"])},
		HostKeyCallback: func(_ string, _ net.Addr, _ ssh.PublicKey) error { return nil },
		ClientVersion:   "SSH-2.0-OpenSSH_9.9",
		Timeout:         5 * time.Second,
	})
	if err == nil {
		t.Fatal("the decoy granted a session")
	}
	r := wait(t, recs, 1)[0]
	if r["decoy_kind"] != "ssh" || r["source"] != "127.0.0.1" || r["client_version"] != "SSH-2.0-OpenSSH_9.9" {
		t.Fatalf("record: %v", r)
	}
	if h, _ := r["hassh"].(string); len(h) != 32 {
		t.Errorf("no HASSH fingerprint: %v", r)
	}
	if r["capture"] != true {
		t.Errorf("the planted key and password were not seen as a capture: %v", r)
	}
	atts := r["attempts"].([]any)
	var methods []string
	for _, a := range atts {
		m := a.(map[string]any)
		methods = append(methods, m["method"].(string))
		if m["user"] != "svc-ledger" {
			t.Errorf("attempt user: %v", m)
		}
	}
	if !strings.Contains(strings.Join(methods, ","), "password") || !strings.Contains(strings.Join(methods, ","), "publickey") {
		t.Errorf("attempts: %v", atts)
	}
	if !strings.Contains(st.render(), `goat_decoy_captures_total{kind="ssh"} 1`) ||
		!strings.Contains(st.render(), `goat_decoy_source_touches_total{source="127.0.0.1",kind="ssh"} 1`) {
		t.Errorf("metrics:\n%s", st.render())
	}
}

func TestSSHServesTheDrawnBannerAndAStableHostKey(t *testing.T) {
	capture(t)
	addr, _ := start(t, "ssh")
	c, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	_ = c.SetDeadline(time.Now().Add(5 * time.Second))
	line := make([]byte, 64)
	n, _ := c.Read(line)
	if got := strings.TrimSpace(string(line[:n])); got != "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5" {
		t.Errorf("banner %q", got)
	}
	a, _ := newSSH(&config{key: key(t), hostKeyTag: "100.127.0.1"}, nil)
	b, _ := newSSH(&config{key: key(t), hostKeyTag: "100.127.0.1"}, nil)
	if !bytes.Equal(a.signer.PublicKey().Marshal(), b.signer.PublicKey().Marshal()) {
		t.Error("the host key changed between two starts")
	}
}

func TestAPortProbeWithoutAnSSHVersionIsNotATouch(t *testing.T) {
	recs := capture(t)
	addr, st := start(t, "ssh")
	c, _ := net.Dial("tcp", addr)
	c.Write([]byte("GET / HTTP/1.0\r\n\r\n"))
	time.Sleep(200 * time.Millisecond)
	c.Close()
	time.Sleep(200 * time.Millisecond)
	if len(recs()) != 0 || st.touches != 0 {
		t.Errorf("a probe counted as a touch: %v", recs())
	}
}

func TestPostgresRecordsUserDatabaseAndPasswordAndRefuses(t *testing.T) {
	recs := capture(t)
	addr, st := start(t, "postgres")
	host, port, _ := net.SplitHostPort(addr)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_, err := pgconn.Connect(ctx, "host="+host+" port="+port+" user=ledger_rw dbname=ledger sslmode=disable password="+vectors["b32"])
	if err == nil || !strings.Contains(err.Error(), "28P01") {
		t.Fatalf("expected a password failure, got %v", err)
	}
	r := wait(t, recs, 1)[0]
	if r["decoy_kind"] != "postgres" || r["user"] != "ledger_rw" || r["database"] != "ledger" ||
		r["password"] != vectors["b32"] || r["capture"] != true {
		t.Fatalf("record: %v", r)
	}
	if !strings.Contains(st.render(), `goat_decoy_touches_total{kind="postgres"} 1`) {
		t.Errorf("metrics:\n%s", st.render())
	}
}

func TestConfigRefusesPrivilegedPortsAndMissingKey(t *testing.T) {
	base := map[string]string{"DECOY_KIND": "postgres", "GOAT_DECOY_RESPOND_KEY": testKey, "DECOY_LISTEN": "127.0.0.1:5433"}
	for name, change := range map[string][2]string{
		"privileged port": {"DECOY_LISTEN", "127.0.0.1:22"},
		"no key":          {"GOAT_DECOY_RESPOND_KEY", ""},
		"other kind":      {"DECOY_KIND", "telnet"},
		"name not addr":   {"DECOY_LISTEN", "decoy.example:5433"},
	} {
		env := map[string]string{}
		for k, v := range base {
			env[k] = v
		}
		env[change[0]] = change[1]
		if _, err := loadConfig(func(n string) string { return env[n] }); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	if _, err := loadConfig(func(n string) string { return base[n] }); err != nil {
		t.Errorf("valid config refused: %v", err)
	}
}

func TestRateLimitPerSource(t *testing.T) {
	st := newState("ssh", 100)
	now := time.Now()
	ok := 0
	for i := 0; i < 30; i++ {
		if st.admit("100.127.0.9", 1, 5, now) {
			ok++
		}
	}
	if ok != 5 || st.limited != 25 {
		t.Errorf("admitted %d, limited %d", ok, st.limited)
	}
}

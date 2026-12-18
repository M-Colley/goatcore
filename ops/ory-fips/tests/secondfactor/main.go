// secondfactor is the second-factor client of ops/ory-fips/tests/probe.sh. For
// each second factor Kratos offers it creates an identity with a password,
// enrols the factor, and signs in again in a fresh browser session:
//
//   - totp: an authenticator app (RFC 6238, HMAC-SHA-1)
//   - lookup: a backup code
//   - webauthn: a security key (ES256, attestation "none")
//
// It plays the app and the key itself, so it needs no browser. It drives
// Kratos's browser flows as a page's script does, with cookies and JSON,
// because Kratos offers security keys in browser flows only.
//
// Usage: secondfactor -ca <ca.pem> -public <url> -admin <url> -rp <id> -origin <origin>
//
// -public must be Kratos's own base_url, so that its cookies and form actions
// match. Output, one line per check: "PASS <text>" or "FAIL <text>". A failure
// in one factor does not stop the next. The exit code is 0 when all passed.
package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base32"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/http/cookiejar"
	"os"
	"strings"
	"time"
)

var (
	public, admin, rpID, origin string
	transport                   *http.Transport
	failed                      bool
)

func pass(f string, a ...any) { fmt.Printf("PASS "+f+"\n", a...) }
func fail(f string, a ...any) { failed = true; fmt.Printf("FAIL "+f+"\n", a...) }

type node struct {
	Attributes struct {
		ID    string `json:"id"`
		Name  string `json:"name"`
		Value any    `json:"value"`
		Text  struct {
			Text    string `json:"text"`
			Context struct {
				Secrets []struct {
					Text string `json:"text"`
				} `json:"secrets"`
			} `json:"context"`
		} `json:"text"`
	} `json:"attributes"`
	Messages []message `json:"messages"`
}

type message struct {
	ID   int    `json:"id"`
	Text string `json:"text"`
}

type flow struct {
	ID string `json:"id"`
	UI struct {
		Action   string    `json:"action"`
		Nodes    []node    `json:"nodes"`
		Messages []message `json:"messages"`
	} `json:"ui"`
}

// reason is what Kratos says about a refused request: the flow's and its
// fields' messages, or the error.
func reason(body []byte) string {
	var r struct {
		flow
		Error struct {
			ID     string `json:"id"`
			Reason string `json:"reason"`
		} `json:"error"`
	}
	if json.Unmarshal(body, &r) != nil {
		return "no JSON answer"
	}
	var out []string
	for _, m := range r.UI.Messages {
		out = append(out, m.Text)
	}
	for _, n := range r.UI.Nodes {
		for _, m := range n.Messages {
			out = append(out, n.Attributes.Name+": "+m.Text)
		}
	}
	if r.Error.ID != "" || r.Error.Reason != "" {
		out = append(out, r.Error.ID+" "+r.Error.Reason)
	}
	return strings.Join(out, "; ")
}

func (f flow) value(name string) string {
	for _, n := range f.UI.Nodes {
		if n.Attributes.Name == name {
			s, _ := n.Attributes.Value.(string)
			return s
		}
	}
	return ""
}

func (f flow) text(id string) *node {
	for i, n := range f.UI.Nodes {
		if n.Attributes.ID == id {
			return &f.UI.Nodes[i]
		}
	}
	return nil
}

// browser is one person's browser session: its own cookies.
type browser struct{ c *http.Client }

func newBrowser() browser {
	jar, _ := cookiejar.New(nil)
	return browser{&http.Client{Jar: jar, Transport: transport, Timeout: 20 * time.Second}}
}

// call sends a JSON request. It returns the status and the body; a dropped
// connection is an error.
func (b browser) call(method, url string, body any) (int, []byte, error) {
	var r io.Reader
	if body != nil {
		j, err := json.Marshal(body)
		if err != nil {
			return 0, nil, err
		}
		r = bytes.NewReader(j)
	}
	req, err := http.NewRequest(method, url, r)
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/json")
	res, err := b.c.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer res.Body.Close()
	data, err := io.ReadAll(res.Body)
	return res.StatusCode, data, err
}

func (b browser) start(path string) (flow, error) {
	var f flow
	code, data, err := b.call("GET", public+path, nil)
	if err != nil {
		return f, err
	}
	if code != http.StatusOK {
		return f, fmt.Errorf("%s answered %d: %s", path, code, reason(data))
	}
	return f, json.Unmarshal(data, &f)
}

func (b browser) submit(f flow, fields map[string]any) (int, []byte, error) {
	fields["csrf_token"] = f.value("csrf_token")
	return b.call("POST", f.UI.Action, fields)
}

// mustSubmit is submit for a step that has to succeed. It returns the flow
// Kratos answers with.
func (b browser) mustSubmit(step string, f flow, fields map[string]any) (flow, error) {
	var next flow
	code, data, err := b.submit(f, fields)
	if err != nil {
		return next, fmt.Errorf("%s: %w", step, err)
	}
	if code != http.StatusOK {
		return next, fmt.Errorf("%s: answered %d: %s", step, code, reason(data))
	}
	return next, json.Unmarshal(data, &next)
}

// password signs in with the password. When the identity has a second factor,
// Kratos sets the session cookie and answers 422, "browser location change
// required", naming the second step; whoami then says what is missing.
func (b browser) password(email, pw string) error {
	f, err := b.start("/self-service/login/browser")
	if err != nil {
		return err
	}
	code, data, err := b.submit(f, map[string]any{"method": "password", "identifier": email, "password": pw})
	if err != nil {
		return fmt.Errorf("password: %w", err)
	}
	if code != http.StatusOK && code != http.StatusUnprocessableEntity {
		return fmt.Errorf("password: answered %d: %s", code, reason(data))
	}
	return nil
}

// assurance returns the session's level, or the id of the error whoami gives.
func (b browser) assurance() string {
	req, _ := http.NewRequest("GET", public+"/sessions/whoami", nil)
	req.Header.Set("Accept", "application/json")
	res, err := b.c.Do(req)
	if err != nil {
		return err.Error()
	}
	defer res.Body.Close()
	var who struct {
		Level string `json:"authenticator_assurance_level"`
		Error struct {
			ID string `json:"id"`
		} `json:"error"`
	}
	if err := json.NewDecoder(res.Body).Decode(&who); err != nil {
		return err.Error()
	}
	if who.Level != "" {
		return who.Level
	}
	return who.Error.ID
}

// factor is one kind of second factor. wrong and right are the fields of a
// sign-in that Kratos must refuse and accept.
type factor interface {
	enrol(b browser, f flow) error
	wrong(f flow) (map[string]any, error)
	right(f flow) (map[string]any, error)
}

func run(name string, x factor) error {
	email := fmt.Sprintf("second-%d@example.org", time.Now().UnixNano())
	pw := "Probe-" + b64(random(18)) + "-pw"
	code, data, err := newBrowser().call("POST", admin+"/admin/identities", map[string]any{
		"schema_id": "probe", "traits": map[string]any{"email": email},
		"credentials": map[string]any{"password": map[string]any{"config": map[string]any{"password": pw}}},
	})
	if err != nil || code != http.StatusCreated {
		return fmt.Errorf("creating the identity: status %d, %v %s", code, err, reason(data))
	}

	b := newBrowser()
	if err := b.password(email, pw); err != nil {
		return err
	}
	settings, err := b.start("/self-service/settings/browser")
	if err != nil {
		return err
	}
	if err := x.enrol(b, settings); err != nil {
		return fmt.Errorf("enrolling: %w", err)
	}
	pass("%s: enrolled", name)

	b = newBrowser()
	if err := b.password(email, pw); err != nil {
		return err
	}
	if got := b.assurance(); got == "session_aal2_required" {
		pass("%s: the password alone does not sign in", name)
	} else {
		fail("%s: after the password alone whoami returned %q, expected session_aal2_required", name, got)
	}
	for _, step := range []struct {
		fields func(flow) (map[string]any, error)
		ok     bool
	}{{x.wrong, false}, {x.right, true}} {
		login, err := b.start("/self-service/login/browser?aal=aal2")
		if err != nil {
			return err
		}
		fields, err := step.fields(login)
		if err != nil {
			return err
		}
		code, data, err := b.submit(login, fields)
		if err != nil {
			return fmt.Errorf("signing in: %w", err)
		}
		got := b.assurance()
		switch {
		case step.ok && code == http.StatusOK && got == "aal2":
			pass("%s: signed in with two factors", name)
		case !step.ok && code >= 400 && code < 500 && got == "session_aal2_required":
			pass("%s: a wrong factor is refused (%s)", name, reason(data))
		case step.ok:
			fail("%s: the right factor was answered %d, then whoami %q: %s", name, code, got, reason(data))
		default:
			fail("%s: a wrong factor was answered %d, then whoami %q", name, code, got)
		}
	}
	return nil
}

// --- authenticator app -------------------------------------------------------

type totp struct{ key []byte }

func (t *totp) code() string {
	m := hmac.New(sha1.New, t.key)
	_ = binary.Write(m, binary.BigEndian, uint64(time.Now().Unix()/30))
	s := m.Sum(nil)
	o := s[len(s)-1] & 15
	return fmt.Sprintf("%06d", (binary.BigEndian.Uint32(s[o:])&0x7fffffff)%1000000)
}

func (t *totp) enrol(b browser, f flow) error {
	n := f.text("totp_secret_key")
	if n == nil {
		return errors.New("the settings flow offers no authenticator app")
	}
	var err error
	t.key, err = base32.StdEncoding.WithPadding(base32.NoPadding).DecodeString(strings.TrimRight(n.Attributes.Text.Text, "="))
	if err != nil {
		return err
	}
	_, err = b.mustSubmit("the code", f, map[string]any{"method": "totp", "totp_code": t.code()})
	return err
}

func (t *totp) wrong(flow) (map[string]any, error) {
	c := []byte(t.code())
	c[0] = '0' + (c[0]-'0'+5)%10
	return map[string]any{"method": "totp", "totp_code": string(c)}, nil
}

func (t *totp) right(flow) (map[string]any, error) {
	return map[string]any{"method": "totp", "totp_code": t.code()}, nil
}

// --- backup codes ------------------------------------------------------------

type lookup struct{ code string }

func (l *lookup) enrol(b browser, f flow) error {
	shown, err := b.mustSubmit("making the codes", f, map[string]any{"method": "lookup_secret", "lookup_secret_regenerate": true})
	if err != nil {
		return err
	}
	n := shown.text("lookup_secret_codes")
	if n == nil || len(n.Attributes.Text.Context.Secrets) == 0 {
		return errors.New("the settings flow shows no backup codes")
	}
	l.code = n.Attributes.Text.Context.Secrets[0].Text
	_, err = b.mustSubmit("confirming the codes", shown, map[string]any{"method": "lookup_secret", "lookup_secret_confirm": true})
	return err
}

func (l *lookup) wrong(flow) (map[string]any, error) {
	return map[string]any{"method": "lookup_secret", "lookup_secret": "00000000"}, nil
}

func (l *lookup) right(flow) (map[string]any, error) {
	return map[string]any{"method": "lookup_secret", "lookup_secret": l.code}, nil
}

// --- security key ------------------------------------------------------------

type securityKey struct {
	id      []byte
	key     *ecdsa.PrivateKey
	counter uint32
}

// clientData is what a browser signs over: the ceremony, Kratos's challenge
// (base64url, from the trigger node) and the page's origin.
func clientData(f flow, trigger, ceremony string) ([]byte, error) {
	var o struct {
		PublicKey struct {
			Challenge string `json:"challenge"`
		} `json:"publicKey"`
	}
	if err := json.Unmarshal([]byte(f.value(trigger)), &o); err != nil || o.PublicKey.Challenge == "" {
		return nil, fmt.Errorf("the flow offers no %s", trigger)
	}
	return json.Marshal(map[string]any{"type": ceremony, "challenge": o.PublicKey.Challenge, "origin": origin, "crossOrigin": false})
}

func (k *securityKey) authData(flags byte) []byte {
	k.counter++
	rp := sha256.Sum256([]byte(rpID))
	return binary.BigEndian.AppendUint32(append(rp[:], flags), k.counter)
}

func (k *securityKey) enrol(b browser, f flow) error {
	var err error
	if k.key, err = ecdsa.GenerateKey(elliptic.P256(), rand.Reader); err != nil {
		return err
	}
	k.id = random(32)
	cd, err := clientData(f, "webauthn_register_trigger", "webauthn.create")
	if err != nil {
		return err
	}
	point, err := k.key.PublicKey.Bytes() // 0x04, X, Y
	if err != nil {
		return err
	}
	// Authenticator data with the new credential: user present (0x01),
	// credential included (0x40), a zero AAGUID, the id, the key as COSE ES256.
	ad := append(k.authData(0x41), make([]byte, 16)...)
	ad = append(binary.BigEndian.AppendUint16(ad, uint16(len(k.id))), k.id...)
	ad = append(ad, 0xa5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 32)
	ad = append(append(append(ad, point[1:33]...), 0x22, 0x58, 32), point[33:]...)
	// CBOR {"fmt": "none", "attStmt": {}, "authData": <bytes>}
	att := append([]byte("\xa3\x63fmt\x64none\x67attStmt\xa0\x68authData\x58"), byte(len(ad)))
	_, err = b.mustSubmit("the key", f, map[string]any{
		"method": "webauthn", "webauthn_register_displayname": "probe key",
		"webauthn_register": k.credential(map[string]any{"attestationObject": b64(append(att, ad...)), "clientDataJSON": b64(cd)}),
	})
	return err
}

func (k *securityKey) credential(response map[string]any) string {
	j, _ := json.Marshal(map[string]any{"id": b64(k.id), "rawId": b64(k.id), "type": "public-key", "response": response})
	return string(j)
}

func (k *securityKey) sign(f flow, key *ecdsa.PrivateKey) (map[string]any, error) {
	cd, err := clientData(f, "webauthn_login_trigger", "webauthn.get")
	if err != nil {
		return nil, err
	}
	ad := k.authData(0x01)
	cdHash := sha256.Sum256(cd)
	digest := sha256.Sum256(append(append([]byte{}, ad...), cdHash[:]...))
	sig, err := ecdsa.SignASN1(rand.Reader, key, digest[:])
	if err != nil {
		return nil, err
	}
	// The second step names the identity in a hidden identifier field.
	return map[string]any{"method": "webauthn", "identifier": f.value("identifier"), "webauthn_login": k.credential(map[string]any{
		"authenticatorData": b64(ad), "clientDataJSON": b64(cd), "signature": b64(sig), "userHandle": "",
	})}, nil
}

func (k *securityKey) wrong(f flow) (map[string]any, error) {
	other, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return nil, err
	}
	return k.sign(f, other)
}

func (k *securityKey) right(f flow) (map[string]any, error) { return k.sign(f, k.key) }

func b64(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

func random(n int) []byte {
	b := make([]byte, n)
	_, _ = rand.Read(b) // never fails since Go 1.24
	return b
}

func main() {
	ca := flag.String("ca", "", "CA certificate file")
	flag.StringVar(&public, "public", "", "Kratos public base URL")
	flag.StringVar(&admin, "admin", "", "Kratos admin URL")
	flag.StringVar(&rpID, "rp", "", "WebAuthn relying party ID")
	flag.StringVar(&origin, "origin", "", "WebAuthn origin")
	flag.Parse()
	pem, err := os.ReadFile(*ca)
	if err != nil {
		fail("secondfactor: %v", err)
		os.Exit(1)
	}
	pool := x509.NewCertPool()
	pool.AppendCertsFromPEM(pem)
	transport = &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool}}

	for _, t := range []struct {
		name string
		x    factor
	}{{"authenticator app", &totp{}}, {"backup code", &lookup{}}, {"security key", &securityKey{}}} {
		if err := run(t.name, t.x); err != nil {
			fail("%s: %v", t.name, err)
		}
	}
	if failed {
		os.Exit(1)
	}
}

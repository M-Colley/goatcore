// oidcissuer is the OpenID Connect issuer of ops/oauth2-proxy-fips/tests/probe.sh.
// It serves, over TLS, the endpoints oauth2-proxy's OIDC provider uses for an
// authorization-code sign-in: discovery, authorize, token, JWKS and userinfo.
// It signs ID tokens with RS256 under an RSA key it makes at start.
//
// It is built with GOFIPS140 and runs with GODEBUG=fips140=only, so the hop
// from oauth2-proxy to the issuer is in the Go Cryptographic Module at both
// ends. It approves every authorization request for one identity, the email
// given by -email; it is a test fixture and holds no user store.
//
// Usage: oidcissuer -addr :8443 -issuer https://issuer:8443 -cert c.pem -key k.pem
//
//	-client-id <id> -client-secret-file <file> -email <email>
package main

import (
	"crypto"
	"crypto/fips140"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"math/big"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"
)

type grant struct {
	redirectURI string
	nonce       string
}

type issuer struct {
	url          string
	clientID     string
	clientSecret string
	email        string
	key          *rsa.PrivateKey
	kid          string

	mu     sync.Mutex
	codes  map[string]grant
	tokens map[string]bool
}

func b64(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

func randomString() string {
	b := make([]byte, 24)
	if _, err := rand.Read(b); err != nil {
		log.Fatal(err)
	}
	return b64(b)
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(v); err != nil {
		log.Print(err)
	}
}

func (s *issuer) sign(claims map[string]any) (string, error) {
	header, err := json.Marshal(map[string]string{"alg": "RS256", "typ": "JWT", "kid": s.kid})
	if err != nil {
		return "", err
	}
	payload, err := json.Marshal(claims)
	if err != nil {
		return "", err
	}
	input := b64(header) + "." + b64(payload)
	digest := sha256.Sum256([]byte(input))
	sig, err := rsa.SignPKCS1v15(rand.Reader, s.key, crypto.SHA256, digest[:])
	if err != nil {
		return "", err
	}
	return input + "." + b64(sig), nil
}

func (s *issuer) discovery(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, map[string]any{
		"issuer":                                s.url,
		"authorization_endpoint":                s.url + "/authorize",
		"token_endpoint":                        s.url + "/token",
		"jwks_uri":                              s.url + "/jwks",
		"userinfo_endpoint":                     s.url + "/userinfo",
		"response_types_supported":              []string{"code"},
		"subject_types_supported":               []string{"public"},
		"id_token_signing_alg_values_supported": []string{"RS256"},
		"scopes_supported":                      []string{"openid", "email", "profile"},
		"token_endpoint_auth_methods_supported": []string{"client_secret_basic", "client_secret_post"},
		"claims_supported":                      []string{"sub", "email", "email_verified"},
	})
}

func (s *issuer) jwks(w http.ResponseWriter, _ *http.Request) {
	pub := s.key.PublicKey
	writeJSON(w, map[string]any{"keys": []map[string]string{{
		"kty": "RSA", "use": "sig", "alg": "RS256", "kid": s.kid,
		"n": b64(pub.N.Bytes()),
		"e": b64(big.NewInt(int64(pub.E)).Bytes()),
	}}})
}

func (s *issuer) authorize(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	if q.Get("response_type") != "code" || q.Get("client_id") != s.clientID {
		http.Error(w, "unsupported response_type or unknown client_id", http.StatusBadRequest)
		return
	}
	redirect, err := url.Parse(q.Get("redirect_uri"))
	if err != nil || redirect.Scheme != "https" {
		http.Error(w, "redirect_uri must be an https URL", http.StatusBadRequest)
		return
	}
	code := randomString()
	s.mu.Lock()
	s.codes[code] = grant{redirectURI: q.Get("redirect_uri"), nonce: q.Get("nonce")}
	s.mu.Unlock()
	rq := redirect.Query()
	rq.Set("code", code)
	rq.Set("state", q.Get("state"))
	redirect.RawQuery = rq.Encode()
	http.Redirect(w, r, redirect.String(), http.StatusFound)
}

func (s *issuer) clientAuthenticated(r *http.Request) bool {
	id, secret, ok := r.BasicAuth()
	if ok {
		// client_secret_basic form-encodes both parts (RFC 6749 section 2.3.1).
		id, _ = url.QueryUnescape(id)
		secret, _ = url.QueryUnescape(secret)
	} else {
		id, secret = r.PostForm.Get("client_id"), r.PostForm.Get("client_secret")
	}
	return id == s.clientID && subtle.ConstantTimeCompare([]byte(secret), []byte(s.clientSecret)) == 1
}

func (s *issuer) token(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost || r.ParseForm() != nil {
		http.Error(w, "POST a form", http.StatusBadRequest)
		return
	}
	if !s.clientAuthenticated(r) {
		w.WriteHeader(http.StatusUnauthorized)
		writeJSON(w, map[string]string{"error": "invalid_client"})
		return
	}
	code := r.PostForm.Get("code")
	s.mu.Lock()
	g, ok := s.codes[code]
	delete(s.codes, code)
	s.mu.Unlock()
	if r.PostForm.Get("grant_type") != "authorization_code" || !ok || g.redirectURI != r.PostForm.Get("redirect_uri") {
		w.WriteHeader(http.StatusBadRequest)
		writeJSON(w, map[string]string{"error": "invalid_grant"})
		return
	}
	now := time.Now()
	claims := map[string]any{
		"iss": s.url, "sub": "probe-subject", "aud": s.clientID,
		"iat": now.Unix(), "exp": now.Add(5 * time.Minute).Unix(),
		"email": s.email, "email_verified": true,
	}
	if g.nonce != "" {
		claims["nonce"] = g.nonce
	}
	idToken, err := s.sign(claims)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	access := randomString()
	s.mu.Lock()
	s.tokens[access] = true
	s.mu.Unlock()
	writeJSON(w, map[string]any{
		"access_token": access, "token_type": "Bearer", "expires_in": 300, "id_token": idToken,
	})
}

func (s *issuer) userinfo(w http.ResponseWriter, r *http.Request) {
	access, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	s.mu.Lock()
	known := ok && s.tokens[access]
	s.mu.Unlock()
	if !known {
		http.Error(w, "unknown access token", http.StatusUnauthorized)
		return
	}
	writeJSON(w, map[string]any{"sub": "probe-subject", "email": s.email, "email_verified": true})
}

func main() {
	addr := flag.String("addr", ":8443", "listen address")
	issuerURL := flag.String("issuer", "", "issuer URL, as clients reach it")
	certFile := flag.String("cert", "", "PEM server certificate")
	keyFile := flag.String("key", "", "PEM server key")
	clientID := flag.String("client-id", "", "the one client this issuer serves")
	secretFile := flag.String("client-secret-file", "", "file holding that client's secret")
	email := flag.String("email", "", "email of the identity every sign-in approves")
	flag.Parse()
	if *issuerURL == "" || *certFile == "" || *keyFile == "" || *clientID == "" || *secretFile == "" || *email == "" {
		fmt.Fprintln(os.Stderr, "usage: oidcissuer -issuer <url> -cert <pem> -key <pem> -client-id <id> -client-secret-file <file> -email <email> [-addr :8443]")
		os.Exit(2)
	}
	if !fips140.Enabled() {
		fmt.Fprintln(os.Stderr, "oidcissuer: the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
		os.Exit(2)
	}
	secret, err := os.ReadFile(*secretFile)
	if err != nil {
		log.Fatal(err)
	}
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		log.Fatal(err)
	}
	s := &issuer{
		url: strings.TrimSuffix(*issuerURL, "/"), clientID: *clientID,
		clientSecret: string(secret), email: *email,
		key: key, kid: randomString()[:8],
		codes: map[string]grant{}, tokens: map[string]bool{},
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/.well-known/openid-configuration", s.discovery)
	mux.HandleFunc("/jwks", s.jwks)
	mux.HandleFunc("/authorize", s.authorize)
	mux.HandleFunc("/token", s.token)
	mux.HandleFunc("/userinfo", s.userinfo)
	srv := &http.Server{
		Addr:              *addr,
		Handler:           mux,
		ReadHeaderTimeout: 10 * time.Second,
		TLSConfig:         &tls.Config{MinVersion: tls.VersionTLS12},
	}
	log.Printf("oidcissuer: serving %s on %s", s.url, *addr)
	log.Fatal(srv.ListenAndServeTLS(*certFile, *keyFile))
}

// Copied into the root of the Kratos and Hydra source trees by
// ops/ory-fips/Dockerfile and compiled into their main package, beside
// tls_groups.go.
//
// Postgres authenticates a password with SCRAM-SHA-256, and the client side
// (pgx, inside Kratos and Hydra) runs PBKDF2 with the password as the HMAC
// key. The Go Cryptographic Module approves an HMAC key of 112 bits or more,
// so a password shorter than 14 bytes is a non-approved use: under
// GODEBUG=fips140=on, the mode of both images, it goes ahead outside approved
// use, and under fips140=only crypto/hmac panics deep inside the first
// database connection.
//
// This stops either program at startup, before any connection, with a
// message that names the rule, when the module is in FIPS mode and the
// Postgres password in DSN (or PGPASSWORD, which pgx reads when DSN carries
// none) is shorter than 14 bytes. The password itself is never printed.

package main

import (
	"crypto/fips140"
	"fmt"
	"net/url"
	"os"
	"strings"
)

const goatMinDBPasswordBytes = 14 // 112 bits, the module's least approved HMAC key

func init() {
	if !fips140.Enabled() {
		return
	}
	if n, ok := goatDBPasswordLen(os.Getenv("DSN"), os.Getenv("PGPASSWORD")); ok && n < goatMinDBPasswordBytes {
		fmt.Fprintf(os.Stderr, "goat FIPS: refusing to start: the database password in DSN is %d bytes. "+
			"Postgres SCRAM-SHA-256 uses it as an HMAC key, and FIPS 140-3 approved mode needs at least %d bytes (112 bits). "+
			"Set a database password of %d bytes or more.\n", n, goatMinDBPasswordBytes, goatMinDBPasswordBytes)
		os.Exit(2)
	}
}

// goatDBPasswordLen returns the length in bytes of the password a Postgres
// DSN carries, in URL form (postgres://user:password@host/db) or keyword
// form (host=... password=...), falling back to pgpassword when the DSN names
// none. ok is false for a DSN that is not Postgres or carries no password.
func goatDBPasswordLen(dsn, pgpassword string) (n int, ok bool) {
	pw := ""
	switch {
	case strings.HasPrefix(dsn, "postgres://"), strings.HasPrefix(dsn, "postgresql://"):
		u, err := url.Parse(dsn)
		if err != nil {
			return 0, false
		}
		if u.User != nil {
			pw, _ = u.User.Password()
		}
		if q := u.Query().Get("password"); q != "" {
			pw = q
		}
	case strings.Contains(dsn, "="):
		pw = goatKeywordValue(dsn, "password")
	default:
		return 0, false
	}
	if pw == "" {
		pw = pgpassword
	}
	if pw == "" {
		return 0, false
	}
	return len(pw), true
}

// goatKeywordValue reads one keyword's value from a libpq keyword/value
// string: values are separated by spaces, may be single-quoted, and take
// backslash escapes.
func goatKeywordValue(s, key string) string {
	for len(s) > 0 {
		s = strings.TrimLeft(s, " \t\n")
		eq := strings.IndexByte(s, '=')
		if eq < 0 {
			return ""
		}
		k := strings.TrimSpace(s[:eq])
		s = strings.TrimLeft(s[eq+1:], " \t\n")
		var v strings.Builder
		quoted := strings.HasPrefix(s, "'")
		if quoted {
			s = s[1:]
		}
		i := 0
		for ; i < len(s); i++ {
			c := s[i]
			if c == '\\' && i+1 < len(s) {
				i++
				v.WriteByte(s[i])
				continue
			}
			if (quoted && c == '\'') || (!quoted && (c == ' ' || c == '\t' || c == '\n')) {
				break
			}
			v.WriteByte(c)
		}
		if i < len(s) {
			i++
		}
		s = s[i:]
		if k == key {
			return v.String()
		}
	}
	return ""
}

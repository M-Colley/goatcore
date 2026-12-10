package config

import (
	"strings"
	"testing"
)

// The portal runs the Go Cryptographic Module in FIPS mode, which refuses an
// HMAC key shorter than 14 bytes. Request signing keys HMAC with "AWS4" plus the
// audit storage secret, so serve refuses a secret under 10 characters at start
// instead of failing each signed request.
func TestValidate_AuditS3SecretKeyLength(t *testing.T) {
	c := baseValidConfig()

	c.AuditS3SecretKey = ""
	if err := c.Validate(); err != nil {
		t.Fatalf("validate without audit storage: %v", err)
	}

	c.AuditS3SecretKey = strings.Repeat("s", MinAuditS3SecretKeyLen-1)
	err := c.Validate()
	if err == nil {
		t.Fatalf("expected an error for a %d-character secret", MinAuditS3SecretKeyLen-1)
	}
	if !strings.Contains(err.Error(), "PORTAL_AUDIT_S3_SECRET_KEY") {
		t.Fatalf("the error does not name PORTAL_AUDIT_S3_SECRET_KEY: %v", err)
	}

	c.AuditS3SecretKey = strings.Repeat("s", MinAuditS3SecretKeyLen)
	if err := c.Validate(); err != nil {
		t.Fatalf("validate with a %d-character secret: %v", MinAuditS3SecretKeyLen, err)
	}
}

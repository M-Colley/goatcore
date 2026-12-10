package fipsmode

import (
	"bytes"
	"crypto/fips140"
	"encoding/json"
	"log/slog"
	"testing"
)

func TestLogReportsProcessState(t *testing.T) {
	var buf bytes.Buffer
	Log(slog.New(slog.NewJSONHandler(&buf, nil)))
	var line map[string]any
	if err := json.Unmarshal(buf.Bytes(), &line); err != nil {
		t.Fatalf("log line is not JSON: %v: %s", err, buf.String())
	}
	if line["msg"] != "goat FIPS" {
		t.Fatalf("msg = %v, want goat FIPS", line["msg"])
	}
	if line["fips140_enabled"] != fips140.Enabled() || line["fips140_enforced"] != fips140.Enforced() {
		t.Fatalf("logged %v/%v, process reports %v/%v",
			line["fips140_enabled"], line["fips140_enforced"], fips140.Enabled(), fips140.Enforced())
	}
	if line["module"] != fips140.Version() {
		t.Fatalf("module = %v, want %v", line["module"], fips140.Version())
	}
}

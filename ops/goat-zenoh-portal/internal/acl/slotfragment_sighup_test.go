package acl

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// A failed SIGHUP after a slot-fragment write is logged and does not fail the apply.
func TestApplySlotFragment_SighupFailureIsLoggedNotReturned(t *testing.T) {
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })

	dir := t.TempDir()
	cfgPath := filepath.Join(dir, "config.json5")
	seed := "{\n    subjects: [\n" + SlotFragmentBegin + "\n" + SlotFragmentEnd + "\n    ],\n}\n"
	if err := os.WriteFile(cfgPath, []byte(seed), 0o644); err != nil {
		t.Fatal(err)
	}
	r := &Renderer{ConfigPath: cfgPath, ContainerName: "zenoh-router", DockerSocketPath: filepath.Join(dir, "docker.sock")}
	r.dial = func(context.Context, string) (net.Conn, error) { return nil, errors.New("no docker here") }
	res, err := r.ApplySlotFragment(context.Background(), []SlotBinding{{Anchor: anchorA}})
	if err != nil || !res.ConfigChanged {
		t.Fatalf("apply = (%+v, %v), want a change and no error", res, err)
	}
	if !strings.Contains(buf.String(), "SIGHUP failed") {
		t.Fatalf("want the SIGHUP failure logged, got:\n%s", buf.String())
	}
}

// With no Docker socket configured the SIGHUP is a no-op and nothing is logged as failed.
func TestApplySlotFragment_NoSocketLogsNoSighupFailure(t *testing.T) {
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })

	dir := t.TempDir()
	cfgPath := filepath.Join(dir, "config.json5")
	seed := "{\n    subjects: [\n" + SlotFragmentBegin + "\n" + SlotFragmentEnd + "\n    ],\n}\n"
	if err := os.WriteFile(cfgPath, []byte(seed), 0o644); err != nil {
		t.Fatal(err)
	}
	r := &Renderer{ConfigPath: cfgPath, ContainerName: "zenoh-router"}
	if _, err := r.ApplySlotFragment(context.Background(), []SlotBinding{{Anchor: anchorA}}); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(buf.String(), "SIGHUP failed") {
		t.Fatalf("SIGHUP reported failed with no socket:\n%s", buf.String())
	}
}

package server

import (
	"context"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/agent"
)

// blockWrite makes the atomic write of path fail by putting a directory where its temporary
// file goes; the returned function lifts the fault.
func blockWrite(t *testing.T, path string) func() {
	t.Helper()
	if err := os.MkdirAll(path+".tmp", 0o700); err != nil {
		t.Fatal(err)
	}
	return func() {
		if err := os.Remove(path + ".tmp"); err != nil {
			t.Fatal(err)
		}
	}
}

func (e *env) statePath(name string) string { return filepath.Join(e.cfg.StateDir, name) }

func (e *env) routerFloor() string {
	return filepath.Join(filepath.Dir(e.cfg.Router.Config), ".carriage-generation.floor")
}

// restart builds a second agent on the same files, as a restart of the service does.
func (e *env) restart() *agent.Agent {
	e.t.Helper()
	a, err := agent.New(e.cfg, e.rt)
	if err != nil {
		e.t.Fatal(err)
	}
	a.Log.SetOutput(io.Discard)
	return a
}

func savedGeneration(t *testing.T, e *env) string {
	t.Helper()
	raw, err := os.ReadFile(e.statePath("generation.json"))
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// A removal whose generation could not be saved is still applied, is reported as not saved, and
// is not undone by a restart without the portal: the older saved generation is refused.
func TestUnsavedRemovalStaysRemovedAcrossAnOfflineRestart(t *testing.T) {
	ctx := context.Background()
	for name, block := range map[string][]string{
		"generation.json":           {"generation.json"},
		"the whole state directory": {"generation.json", "generation.floor", "central-archive.json"},
	} {
		t.Run(name, func(t *testing.T) {
			e := newEnv(t)
			e.publish(doc(1, source(srcA, "cr_a"), source(srcB, "cr_b")))
			if err := e.agent.Pull(ctx); err != nil || !admits(e.liveConfig(), srcA) {
				t.Fatalf("generation 1: %v", err)
			}
			first := e.gen
			var lift []func()
			for _, f := range block {
				lift = append(lift, blockWrite(t, e.statePath(f)))
			}
			e.publish(doc(2, source(srcB, "cr_b")))
			err := e.agent.Pull(ctx)
			if err == nil || !strings.Contains(err.Error(), "not saved") {
				t.Fatalf("a removal that was not saved reported: %v", err)
			}
			if admits(e.liveConfig(), srcA) || !admits(e.liveConfig(), srcB) {
				t.Fatal("the removal was not applied to the router")
			}
			st := e.agent.Status()
			if st.Generation != 2 || !strings.Contains(st.StateError, "not saved") || e.agent.Health().OverallColor != "red" {
				t.Fatalf("status: generation %d, state_error %q, health %s", st.Generation, st.StateError, e.agent.Health().OverallColor)
			}
			if !strings.Contains(savedGeneration(t, e), `"generation":1`) {
				t.Fatal("this test needs the older generation left on disk")
			}

			// Restart with the portal out of reach: the failed pull does not bring generation 1 back.
			e.portal.Close()
			again := e.restart()
			if err := again.Pull(ctx); err == nil {
				t.Fatal("pull from a closed portal succeeded")
			}
			_ = again.Reconcile(ctx)
			if admits(e.liveConfig(), srcA) {
				t.Fatal("the offline restart re-admitted the removed source")
			}
			if admits(e.liveConfig(), srcB) {
				t.Fatal("a source is carried under a generation the pod could not prove current")
			}
			st = again.Status()
			if st.Generation != 0 || !strings.Contains(st.StateError, "older than generation 2") || st.SourcesWanted != 0 ||
				again.Health().OverallColor != "red" {
				t.Fatalf("status after restart: generation %d, wanted %d, state_error %q", st.Generation, st.SourcesWanted, st.StateError)
			}
			if out, _, err := again.Render(); err != nil || admits(string(out), srcA) || admits(string(out), srcB) {
				t.Fatalf("render from the saved state carries a source (%v)", err)
			}
			if _, err := again.Authorize("lead.g1"); err == nil {
				t.Fatal("the refused generation still names local authority")
			}
			// The older signed generation is refused by hand too.
			if err := again.Adopt(ctx, first); err == nil || !strings.Contains(err.Error(), "lower") {
				t.Fatalf("adopt of the older generation: %v", err)
			}
			if admits(e.liveConfig(), srcA) {
				t.Fatal("adopt re-admitted the removed source")
			}

			// The current generation, supplied by hand once the fault is gone, recovers the pod.
			for _, f := range lift {
				f()
			}
			if err := again.Adopt(ctx, e.gen); err != nil {
				t.Fatalf("adopt of the current generation: %v", err)
			}
			if admits(e.liveConfig(), srcA) || !admits(e.liveConfig(), srcB) {
				t.Fatal("after recovery: want b only")
			}
			if st := again.Status(); st.Generation != 2 || st.StateError != "" {
				t.Fatalf("status after recovery: generation %d, state_error %q", st.Generation, st.StateError)
			}
			if st := e.restart().Status(); st.Generation != 2 || st.StateError != "" {
				t.Fatalf("after one more restart: generation %d, state_error %q", st.Generation, st.StateError)
			}
		})
	}
}

// A save that failed is tried again at the next tick and at the next pull of the same generation.
func TestUnsavedGenerationIsSavedAtTheNextTick(t *testing.T) {
	ctx := context.Background()
	for name, retry := range map[string]func(e *env) error{
		"tick": func(e *env) error { return e.agent.Reconcile(ctx) },
		"pull": func(e *env) error { return e.agent.Pull(ctx) },
	} {
		t.Run(name, func(t *testing.T) {
			e := newEnv(t)
			e.publish(doc(1, source(srcA, "cr_a")))
			if err := e.agent.Pull(ctx); err != nil {
				t.Fatal(err)
			}
			lift := blockWrite(t, e.statePath("generation.json"))
			e.publish(doc(2))
			if err := e.agent.Pull(ctx); err == nil {
				t.Fatal("a removal that was not saved reported success")
			}
			if name == "pull" {
				if err := e.agent.Pull(ctx); err == nil || !strings.Contains(err.Error(), "not saved") {
					t.Fatalf("the same generation again, still not saved: %v", err)
				}
			}
			lift()
			if err := retry(e); err != nil {
				t.Fatal(err)
			}
			if st := e.agent.Status(); st.StateError != "" || st.Generation != 2 {
				t.Fatalf("state_error %q, generation %d", st.StateError, st.Generation)
			}
			if !strings.Contains(savedGeneration(t, e), `"generation":2`) {
				t.Fatal("generation 2 is not on disk")
			}
			again := e.restart()
			_ = again.Reconcile(ctx)
			if st := again.Status(); st.Generation != 2 || st.StateError != "" || admits(e.liveConfig(), srcA) {
				t.Fatalf("after restart: generation %d, state_error %q", st.Generation, st.StateError)
			}
		})
	}
}

// With every write working, a removal is saved with both floor records and holds across a restart.
func TestSavedRemovalHoldsAcrossARestart(t *testing.T) {
	ctx := context.Background()
	e := newEnv(t)
	e.publish(doc(1, source(srcA, "cr_a"), source(srcB, "cr_b")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	e.publish(doc(2, source(srcB, "cr_b")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{e.statePath("generation.floor"), e.routerFloor()} {
		if raw, err := os.ReadFile(p); err != nil || string(raw) != "2\n" {
			t.Fatalf("floor record %s: %q %v", p, raw, err)
		}
	}
	again := e.restart()
	if err := again.Reconcile(ctx); err != nil {
		t.Fatal(err)
	}
	if st := again.Status(); st.Generation != 2 || st.StateError != "" || admits(e.liveConfig(), srcA) || !admits(e.liveConfig(), srcB) {
		t.Fatalf("after restart: generation %d, state_error %q", st.Generation, st.StateError)
	}
}

// A generation that only adds, applied but not saved, reports the failure; after a restart the
// older saved generation is refused like any other that fell behind.
func TestUnsavedAdditionIsReportedAndNotRenderedFromOlderState(t *testing.T) {
	ctx := context.Background()
	e := newEnv(t)
	e.publish(doc(1, source(srcB, "cr_b")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	blockWrite(t, e.statePath("generation.json"))
	e.publish(doc(2, source(srcA, "cr_a"), source(srcB, "cr_b")))
	if err := e.agent.Pull(ctx); err == nil || !strings.Contains(err.Error(), "not saved") {
		t.Fatalf("pull: %v", err)
	}
	if st := e.agent.Status(); !strings.Contains(st.StateError, "not saved") {
		t.Fatalf("state_error %q", st.StateError)
	}
	again := e.restart()
	_ = again.Reconcile(ctx)
	if st := again.Status(); st.Generation != 0 || st.StateError == "" || admits(e.liveConfig(), srcA) || admits(e.liveConfig(), srcB) {
		t.Fatalf("after restart: generation %d, state_error %q", st.Generation, st.StateError)
	}
}

// A floor record that cannot be read as a generation number stops the service; it is not skipped.
func TestUnreadableFloorRecordIsRefused(t *testing.T) {
	ctx := context.Background()
	e := newEnv(t)
	e.publish(doc(1, source(srcA, "cr_a")))
	if err := e.agent.Pull(ctx); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{e.statePath("generation.floor"), e.routerFloor()} {
		if err := os.WriteFile(p, []byte("0\n"), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := agent.New(e.cfg, e.rt); err == nil || !strings.Contains(err.Error(), "generation floor") {
			t.Fatalf("%s: %v", p, err)
		}
		if err := os.WriteFile(p, []byte("1\n"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
}

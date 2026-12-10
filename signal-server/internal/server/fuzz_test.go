// fuzz_test.go: native Go fuzz targets for the signal server.
//
// FuzzForward and FuzzPresenceUpdate feed the two federation RPCs a federated
// signal server can call (Server.Forward and Server.PresenceUpdate) from the
// protobuf bytes of EncryptedMessage and PresenceDelta: the input an outside
// actor controls (ADR 1314). FuzzProtoUnmarshalEncryptedMessage and
// FuzzRegistryRegisterDeliverUnregister cover the unmarshal-and-correlate
// path and the in-memory registry.
//
// `go test` runs every target on its seeds: the f.Add calls and the files in
// testdata/fuzz/<target>/, where a crash input is committed with its fix.
// Long runs: `go test -run '^$' -fuzz=FuzzForward -fuzztime=60s ./internal/server/`
// on a build host, after generating gen/ (docs/design/fuzzing-and-property-tests.md).

package server

import (
	"context"
	"io"
	"log/slog"
	"maps"
	"slices"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/protobuf/proto"

	federationpb "github.com/usareur-af/goatcore/signal-server/gen/federation"
	signalpb "github.com/usareur-af/goatcore/signal-server/gen/signalexchange"
)

// FuzzProtoUnmarshalEncryptedMessage exercises the deserialization boundary
// for EncryptedMessage with arbitrary input. Verifies (a) Unmarshal does not
// panic on adversary-chosen bytes, (b) the resulting message — when Unmarshal
// succeeds — is safely consumable by the helper that observes its Body
// (correlationID), which is what the runtime hot path does.
func FuzzProtoUnmarshalEncryptedMessage(f *testing.F) {
	// Seed corpus: a few representative shapes — empty body, short body,
	// realistic body length. The fuzzer mutates from these.
	f.Add([]byte{})
	f.Add([]byte{0x22, 0x00})                        // body=""
	f.Add([]byte{0x22, 0x04, 'p', 'i', 'n', 'g'})    // body="ping"
	f.Add([]byte{0x22, 0x10, 0xde, 0xad, 0xbe, 0xef, // 16-byte random body
		0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c})

	f.Fuzz(func(t *testing.T, data []byte) {
		var msg signalpb.EncryptedMessage
		if err := proto.Unmarshal(data, &msg); err != nil {
			// Malformed proto: error return is the contract; nothing else
			// to check.
			return
		}
		// Successful Unmarshal — exercise the downstream surface that
		// runtime code immediately invokes. correlationID reads Body and
		// returns a string; must not panic on any successfully-unmarshaled
		// message regardless of body shape.
		_ = correlationID(&msg)
	})
}

// FuzzRegistryRegisterDeliverUnregister exercises the in-memory registry's
// public surface (Register/deliver/Unregister) with arbitrary keys and
// payload bodies. Catches:
//   - panics from edge-case keys (empty, very long, non-UTF8 bytes coerced
//     to string)
//   - data races when run with -race (use `go test -race -fuzz=...`)
//   - leaked outbound channels from interleaved register/unregister
func FuzzRegistryRegisterDeliverUnregister(f *testing.F) {
	f.Add("", []byte{})
	f.Add("peer-A", []byte("hello"))
	f.Add(string([]byte{0xff, 0xfe, 0x00}), []byte{0x00, 0x01, 0x02})

	f.Fuzz(func(t *testing.T, key string, body []byte) {
		r := newRegistry()
		ps := r.register(key)
		_ = r.deliver(key, &signalpb.EncryptedMessage{Body: body})
		r.unregister(key, ps)
	})
}

// newFuzzServer returns a Server with presence-sync on and no federation
// peers: Forward and PresenceUpdate run their whole local path and nothing is
// sent anywhere.
func newFuzzServer(f *testing.F) *Server {
	f.Helper()
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	s, err := New("fuzz-node", logger, prometheus.NewRegistry(), nil, &Config{PresenceSyncEnabled: true})
	if err != nil {
		f.Fatalf("New: %v", err)
	}
	f.Cleanup(func() { _ = s.Close() })
	return s
}

// FuzzForward feeds Server.Forward an EncryptedMessage unmarshaled from the
// input, with one peer ("peer-B") registered. Forward must not panic, must
// report Delivered only for the registered key, and a delivered message must
// reach that peer's queue unchanged.
func FuzzForward(f *testing.F) {
	s := newFuzzServer(f)
	ps := s.registry.register("peer-B")

	f.Fuzz(func(t *testing.T, data []byte) {
		var msg signalpb.EncryptedMessage
		if err := proto.Unmarshal(data, &msg); err != nil {
			return
		}
		res, err := s.Forward(context.Background(), &msg)
		if err != nil {
			t.Fatalf("Forward returned an error: %v", err)
		}
		if !res.GetDelivered() {
			return
		}
		if got := msg.GetRemoteKey(); got != "peer-B" {
			t.Fatalf("Delivered for remoteKey %q, which is not registered", got)
		}
		select {
		case queued := <-ps.outbound:
			ps.release(queued)
			if !proto.Equal(queued, &msg) {
				t.Fatalf("queued message differs from the one forwarded")
			}
		default:
			t.Fatalf("Delivered, but nothing reached peer-B's queue")
		}
	})
}

// FuzzPresenceUpdate feeds Server.PresenceUpdate a PresenceDelta unmarshaled
// from the input, starting each time from the same state: site-b at epoch 5
// owning key-1, site-c owning key-2. It must not panic, and afterwards:
//   - a delta with no node, or an epoch below the sender's last, changes nothing;
//   - otherwise the sender's epoch is the delta's;
//   - after a full snapshot the sender owns exactly the keys in added;
//   - after an incremental delta the sender owns no key in removed, and every
//     key in added and not in removed;
//   - keys owned by other nodes change only when the delta adds them.
func FuzzPresenceUpdate(f *testing.F) {
	s := newFuzzServer(f)
	p := s.presence

	f.Fuzz(func(t *testing.T, data []byte) {
		var d federationpb.PresenceDelta
		if err := proto.Unmarshal(data, &d); err != nil {
			return
		}
		p.mu.Lock()
		p.epochByNode = map[string]uint64{"site-b": 5}
		p.ownerByKey = map[string]string{"key-1": "site-b", "key-2": "site-c"}
		before := maps.Clone(p.ownerByKey)
		beforeEpoch := maps.Clone(p.epochByNode)
		p.mu.Unlock()

		ack, err := s.PresenceUpdate(context.Background(), &d)
		if err != nil {
			t.Fatalf("PresenceUpdate returned an error: %v", err)
		}
		if ack.GetNode() != "fuzz-node" {
			t.Fatalf("ack names node %q, want fuzz-node", ack.GetNode())
		}

		p.mu.RLock()
		after := maps.Clone(p.ownerByKey)
		afterEpoch := maps.Clone(p.epochByNode)
		p.mu.RUnlock()

		node := d.GetNode()
		if node == "" || d.GetEpoch() < beforeEpoch[node] {
			if !maps.Equal(after, before) || !maps.Equal(afterEpoch, beforeEpoch) {
				t.Fatalf("ignored delta (node %q, epoch %d) changed state: %v -> %v", node, d.GetEpoch(), before, after)
			}
			return
		}
		if afterEpoch[node] != d.GetEpoch() {
			t.Fatalf("epoch for %q = %d, want %d", node, afterEpoch[node], d.GetEpoch())
		}
		for k, owner := range before {
			if owner != node && after[k] != owner && !slices.Contains(d.GetAdded(), k) {
				t.Fatalf("key %q of node %q changed owner to %q", k, owner, after[k])
			}
		}
		if d.GetFull() {
			for k, owner := range after {
				if owner == node && !slices.Contains(d.GetAdded(), k) {
					t.Fatalf("full snapshot from %q left it owning %q, not in added", node, k)
				}
			}
			for _, k := range d.GetAdded() {
				if after[k] != node {
					t.Fatalf("full snapshot from %q: added key %q owned by %q", node, k, after[k])
				}
			}
			return
		}
		for _, k := range d.GetRemoved() {
			if after[k] == node {
				t.Fatalf("delta from %q removed %q, still owned by it", node, k)
			}
		}
		for _, k := range d.GetAdded() {
			if !slices.Contains(d.GetRemoved(), k) && after[k] != node {
				t.Fatalf("delta from %q added %q, owned by %q", node, k, after[k])
			}
		}
	})
}

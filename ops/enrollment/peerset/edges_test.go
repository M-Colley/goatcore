package peerset

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func savedJSON(t *testing.T, ps *PeerSet) map[string]json.RawMessage {
	t.Helper()
	path := filepath.Join(t.TempDir(), "peers.json")
	if err := ps.Save(path); err != nil {
		t.Fatalf("Save: %v", err)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var doc map[string]json.RawMessage
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	return doc
}

func TestSave_NilListsBecomeEmptyArraysAndMinVersionIsStamped(t *testing.T) {
	doc := savedJSON(t, &PeerSet{})
	for _, k := range []string{"peers", "relays", "deprecated_peers"} {
		if string(doc[k]) != "[]" {
			t.Errorf("%s = %s, want []", k, doc[k])
		}
	}
	var md Metadata
	if err := json.Unmarshal(doc["metadata"], &md); err != nil {
		t.Fatal(err)
	}
	if md.SchemaMinVersion != SchemaVersion {
		t.Errorf("schema_min_compatible_version = %d, want %d", md.SchemaMinVersion, SchemaVersion)
	}
}

func TestSave_KeepsRelaysDeprecatedPeersAndAnExplicitMinVersion(t *testing.T) {
	ps := emptyV2()
	ps.Metadata.SchemaMinVersion = 1
	ps.Relays = []Relay{{Name: "relay-a"}}
	ps.DeprecatedPeers = []DeprecatedPeer{{Peer: samplePeer("old", "PUB9", "198.18.0.9"), RemovedAt: time.Unix(1, 0).UTC()}}
	doc := savedJSON(t, ps)
	var relays []Relay
	var dep []DeprecatedPeer
	var md Metadata
	if err := json.Unmarshal(doc["relays"], &relays); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(doc["deprecated_peers"], &dep); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(doc["metadata"], &md); err != nil {
		t.Fatal(err)
	}
	if len(relays) != 1 || relays[0].Name != "relay-a" || len(dep) != 1 || dep[0].Name != "old" {
		t.Fatalf("lists not kept: relays %+v deprecated %+v", relays, dep)
	}
	if md.SchemaMinVersion != 1 {
		t.Fatalf("schema_min_compatible_version = %d, want the caller's 1", md.SchemaMinVersion)
	}
}

func TestUpsert_ReplacementCollidesWithALaterPeer(t *testing.T) {
	ps := emptyV2()
	_ = ps.Upsert(samplePeer("lab-a", "PUB1", "198.18.0.1"))
	_ = ps.Upsert(samplePeer("lab-b", "PUB2", "198.18.0.2"))
	if err := ps.Upsert(samplePeer("lab-a", "PUB2", "198.18.0.1")); !errors.Is(err, ErrDuplicatePubkey) {
		t.Fatalf("err = %v, want ErrDuplicatePubkey", err)
	}
	if err := ps.Upsert(samplePeer("lab-a", "PUB1", "198.18.0.2")); !errors.Is(err, ErrDuplicateAddress) {
		t.Fatalf("err = %v, want ErrDuplicateAddress", err)
	}
}

func TestUpsert_LastOperationDefaultsOnlyWhenUnset(t *testing.T) {
	ps := emptyV2()
	fresh := samplePeer("lab-a", "PUB1", "198.18.0.1")
	fresh.Metadata.LastOperation = "import"
	_ = ps.Upsert(fresh)
	_ = ps.Upsert(samplePeer("lab-b", "PUB2", "198.18.0.2"))
	if a, _ := ps.Lookup("lab-a"); a.Metadata.LastOperation != "import" {
		t.Errorf("new row: last_operation = %q, want import", a.Metadata.LastOperation)
	}
	if b, _ := ps.Lookup("lab-b"); b.Metadata.LastOperation != "upsert" {
		t.Errorf("new row: last_operation = %q, want upsert", b.Metadata.LastOperation)
	}
	repl := samplePeer("lab-b", "PUB2", "198.18.0.2")
	repl.Metadata.LastOperation = "migrate"
	_ = ps.Upsert(repl)
	_ = ps.Upsert(samplePeer("lab-a", "PUB1", "198.18.0.1"))
	if b, _ := ps.Lookup("lab-b"); b.Metadata.LastOperation != "migrate" {
		t.Errorf("replacement: last_operation = %q, want migrate", b.Metadata.LastOperation)
	}
	if a, _ := ps.Lookup("lab-a"); a.Metadata.LastOperation != "upsert" {
		t.Errorf("replacement: last_operation = %q, want upsert", a.Metadata.LastOperation)
	}
}

func TestRotateAndResurrectFindALaterRow(t *testing.T) {
	ps := emptyV2()
	_ = ps.Upsert(samplePeer("lab-a", "PUB1", "198.18.0.1"))
	_ = ps.Upsert(samplePeer("lab-b", "PUB2", "198.18.0.2"))
	_ = ps.Upsert(samplePeer("lab-c", "PUB3", "198.18.0.3"))
	if err := ps.RotatePubkey("lab-b", "PUB2b", "test"); err != nil {
		t.Fatalf("rotate second row: %v", err)
	}
	if b, _ := ps.Lookup("lab-b"); b.CurrentPubkey != "PUB2b" {
		t.Fatalf("lab-b pubkey = %q", b.CurrentPubkey)
	}
	_ = ps.Remove("lab-a", "gone")
	_ = ps.Remove("lab-c", "gone")
	if err := ps.Resurrect("lab-c"); err != nil {
		t.Fatalf("resurrect second deprecated row: %v", err)
	}
	if _, ok := ps.Lookup("lab-c"); !ok {
		t.Fatal("lab-c not back")
	}
	if _, ok := ps.LookupDeprecated("lab-a"); !ok {
		t.Fatal("lab-a left deprecated_peers")
	}
}

func TestValidate_DeprecatedRowNeedsANameAndForwarderNeedsAHost(t *testing.T) {
	ps := emptyV2()
	ps.DeprecatedPeers = []DeprecatedPeer{{Peer: Peer{Name: ""}, RemovedAt: time.Unix(1, 0)}}
	if err := ps.Validate(); !errors.Is(err, ErrSchemaInvalid) || !strings.Contains(err.Error(), "empty name") {
		t.Fatalf("empty deprecated name: err = %v", err)
	}
	ps = emptyV2()
	ps.DeprecatedPeers = []DeprecatedPeer{{Peer: Peer{Name: "old"}, RemovedAt: time.Unix(1, 0)}}
	if err := ps.Validate(); err != nil {
		t.Fatalf("named deprecated row refused: %v", err)
	}
	for _, f := range []ActiveForwarder{{Tier: "t"}, {Host: "h"}} {
		ps := emptyV2()
		ps.ActiveForwarder = &f
		if err := ps.Validate(); !errors.Is(err, ErrSchemaInvalid) {
			t.Errorf("forwarder %+v: err = %v, want ErrSchemaInvalid", f, err)
		}
	}
	ps = emptyV2()
	ps.ActiveForwarder = &ActiveForwarder{Tier: "t", Host: "h"}
	if err := ps.Validate(); err != nil {
		t.Fatalf("complete forwarder refused: %v", err)
	}
}

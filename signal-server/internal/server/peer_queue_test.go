package server

import (
	"errors"
	"testing"

	"google.golang.org/protobuf/proto"

	signalpb "github.com/usareur-af/goatcore/signal-server/gen/signalexchange"
)

func sized(n int) *signalpb.EncryptedMessage {
	return &signalpb.EncryptedMessage{Key: "from", RemoteKey: "to", Body: make([]byte, n)}
}

// A 50-peer ML-KEM burst (49 offers of about 3.1 KB) fits the default queue;
// the old 16-message queue dropped 33 of them.
func TestPeerQueueDefaultHoldsMLKEMBurst(t *testing.T) {
	r := newRegistry()
	ps := r.register("to")
	for i := 0; i < 49; i++ {
		if err := r.deliver("to", sized(3100)); err != nil {
			t.Fatalf("offer %d: %v", i+1, err)
		}
	}
	if got := len(ps.outbound); got != 49 {
		t.Fatalf("queued %d, want 49", got)
	}
}

func TestPeerQueueMessageLimit(t *testing.T) {
	r := newRegistryWithQueue(4, 1<<20)
	r.register("to")
	for i := 0; i < 4; i++ {
		if err := r.deliver("to", sized(10)); err != nil {
			t.Fatalf("message %d: %v", i+1, err)
		}
	}
	if err := r.deliver("to", sized(10)); !errors.Is(err, errOutboundFull) {
		t.Fatalf("fifth message: got %v, want errOutboundFull", err)
	}
}

func TestPeerQueueByteLimitAndRelease(t *testing.T) {
	m := sized(1000)
	size := int64(proto.Size(m))
	r := newRegistryWithQueue(100, 3*size)
	ps := r.register("to")
	for i := 0; i < 3; i++ {
		if err := r.deliver("to", sized(1000)); err != nil {
			t.Fatalf("message %d: %v", i+1, err)
		}
	}
	if err := r.deliver("to", sized(1000)); !errors.Is(err, errOutboundFull) {
		t.Fatalf("past the byte budget: got %v, want errOutboundFull", err)
	}
	if got := ps.queued.Load(); got != 3*size {
		t.Fatalf("queued bytes %d after a refused message, want %d", got, 3*size)
	}
	ps.release(<-ps.outbound)
	if err := r.deliver("to", sized(1000)); err != nil {
		t.Fatalf("after one dequeue: %v", err)
	}
	for len(ps.outbound) > 0 {
		ps.release(<-ps.outbound)
	}
	if got := ps.queued.Load(); got != 0 {
		t.Fatalf("queued bytes %d after draining, want 0", got)
	}
}

// A message larger than the whole byte budget still reaches a peer whose queue
// is empty, as it did before the budget existed; behind other messages it is
// dropped.
func TestPeerQueueOversizeMessage(t *testing.T) {
	r := newRegistryWithQueue(10, 100)
	ps := r.register("to")
	if err := r.deliver("to", sized(500)); err != nil {
		t.Fatalf("oversize into an empty queue: %v", err)
	}
	if err := r.deliver("to", sized(500)); !errors.Is(err, errOutboundFull) {
		t.Fatalf("oversize behind another: got %v, want errOutboundFull", err)
	}
	ps.release(<-ps.outbound)
	if got := ps.queued.Load(); got != 0 {
		t.Fatalf("queued bytes %d, want 0", got)
	}
}

// A refused channel send (message limit reached first) gives its bytes back.
func TestPeerQueueRefusedSendReturnsBytes(t *testing.T) {
	r := newRegistryWithQueue(1, 1<<20)
	ps := r.register("to")
	_ = r.deliver("to", sized(10))
	before := ps.queued.Load()
	if err := r.deliver("to", sized(10)); !errors.Is(err, errOutboundFull) {
		t.Fatalf("got %v, want errOutboundFull", err)
	}
	if got := ps.queued.Load(); got != before {
		t.Fatalf("queued bytes %d after a refused send, want %d", got, before)
	}
}

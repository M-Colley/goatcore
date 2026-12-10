package server

import (
	"errors"
	"sync"
	"sync/atomic"

	"google.golang.org/protobuf/proto"

	signalpb "github.com/usareur-af/goatcore/signal-server/gen/signalexchange"
)

// errUnknownPeer is returned by registry.deliver when the target key isn't
// registered at this signal server. The caller (Send / ConnectStream's
// inbound pump) uses this to decide whether to try the federation path.
var errUnknownPeer = errors.New("peer not registered here")

// errOutboundFull is returned when a peer's outbound queue is at either of its
// limits (messages or bytes): the message is dropped rather than blocking
// inbound traffic from other peers. Upstream NetBird signal (v0.85.0) has no
// queue: it sends to the target stream under a per-peer mutex and cancels the
// target peer after a send timeout.
var errOutboundFull = errors.New("peer outbound channel full")

// peerStream is one half of a duplex stream.
//
// outbound carries messages the server wants to deliver to the registered
// peer; the ConnectStream handler pumps it to the gRPC stream.
//
// evicted is closed exactly once by register() when a later registration
// for the same key takes over. The ConnectStream handler selects on it
// alongside outbound and exits when it fires.
//
// Design note: we deliberately do NOT close `outbound` on eviction. A
// concurrent deliver() that read the ps pointer before eviction might
// still try to send on it after eviction — sending on a closed channel
// panics and would crash the server. Keeping outbound open lets that
// send either succeed (harmlessly, nobody will read it) or hit the
// select default (queue full); the old peerStream is GC'd once the
// evicted-stream handler returns.
//
// queued is the wire size of the messages in outbound. deliver adds a
// message's size before queueing it and the ConnectStream handler subtracts it
// (release) after taking the message off the queue, so a peer's queue holds at
// most maxBytes, whatever the message count.
type peerStream struct {
	outbound chan *signalpb.EncryptedMessage
	evicted  chan struct{}
	queued   atomic.Int64
	maxBytes int64
}

// Default per-peer outbound queue limits. A peer that comes up in a mesh of N
// receives about N-1 offers at once; with ML-KEM each is about 3.1 KB on the
// wire (NetBird 0.85, hybrid key in the offer), against about 0.8 KB without.
// 128 messages and 256 KiB hold that burst for about 80 peers, and bound a
// slow peer's queue at 256 KiB (1,000 slow peers: 250 MiB, inside the
// fleet's 512 MiB limit on signal).
const (
	defaultPeerQueueMessages = 128
	defaultPeerQueueBytes    = 256 << 10
)

// reserve accounts size bytes against the queue. It refuses when the bytes
// would pass maxBytes, except into an empty queue, so a single message larger
// than the budget is still delivered to a peer that is keeping up.
func (ps *peerStream) reserve(size int64) bool {
	for {
		cur := ps.queued.Load()
		if cur > 0 && cur+size > ps.maxBytes {
			return false
		}
		if ps.queued.CompareAndSwap(cur, cur+size) {
			return true
		}
	}
}

// release returns a dequeued message's bytes to the queue's budget.
func (ps *peerStream) release(msg *signalpb.EncryptedMessage) {
	ps.queued.Add(-int64(proto.Size(msg)))
}

// registry is the in-memory map of WireGuard public key → peer stream.
// Two guarantees:
//   - Only one stream per key at a time; re-registration evicts the previous
//     stream (upstream Netbird behavior; clients re-register after reconnect).
//   - Eviction closes the displaced stream's outbound channel so the serving
//     goroutine returns promptly instead of dangling.
type registry struct {
	mu    sync.RWMutex
	peers map[string]*peerStream

	queueMessages int
	queueBytes    int64
}

func newRegistry() *registry {
	return newRegistryWithQueue(0, 0)
}

// newRegistryWithQueue sets the per-peer outbound queue limits; zero or less
// takes the default.
func newRegistryWithQueue(messages int, bytes int64) *registry {
	if messages <= 0 {
		messages = defaultPeerQueueMessages
	}
	if bytes <= 0 {
		bytes = defaultPeerQueueBytes
	}
	return &registry{peers: make(map[string]*peerStream), queueMessages: messages, queueBytes: bytes}
}

// keys returns a snapshot of the currently-registered peer keys — the local
// presence set pushed to federation peers (ADR 1108).
func (r *registry) keys() []string {
	r.mu.RLock()
	defer r.mu.RUnlock()
	out := make([]string, 0, len(r.peers))
	for k := range r.peers {
		out = append(out, k)
	}
	return out
}

// register returns a fresh peerStream for key and evicts any previous one
// by closing its `evicted` channel. The outbound queue is bounded in
// messages and bytes: a peer that can't keep up drops messages rather than
// blocking the server.
func (r *registry) register(key string) *peerStream {
	r.mu.Lock()
	defer r.mu.Unlock()
	if old, ok := r.peers[key]; ok {
		close(old.evicted)
	}
	ps := &peerStream{
		outbound: make(chan *signalpb.EncryptedMessage, r.queueMessages),
		evicted:  make(chan struct{}),
		maxBytes: r.queueBytes,
	}
	r.peers[key] = ps
	return ps
}

// unregister removes the entry only if ps is still the current registration
// for key. This avoids a race where a quick re-register followed by the old
// goroutine's deferred unregister would evict the new (valid) stream.
func (r *registry) unregister(key string, ps *peerStream) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.peers[key] == ps {
		delete(r.peers, key)
	}
}

// deliver attempts a non-blocking send to the target peer's outbound queue.
// Returns errUnknownPeer if the key isn't registered here, errOutboundFull if
// the queue is at its message or byte limit.
func (r *registry) deliver(key string, msg *signalpb.EncryptedMessage) error {
	r.mu.RLock()
	ps, ok := r.peers[key]
	r.mu.RUnlock()
	if !ok {
		return errUnknownPeer
	}
	size := int64(proto.Size(msg))
	if !ps.reserve(size) {
		return errOutboundFull
	}
	select {
	case ps.outbound <- msg:
		return nil
	default:
		ps.queued.Add(-size)
		return errOutboundFull
	}
}

// count returns the number of peers currently registered. Exposed for the
// Prometheus connected-peer gauge.
func (r *registry) count() int {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return len(r.peers)
}

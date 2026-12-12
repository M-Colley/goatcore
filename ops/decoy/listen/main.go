// SPDX-License-Identifier: Apache-2.0

// goat-decoy-listen answers one decoy kind, SSH or PostgreSQL, on the ports a goatnet's
// declaration draws (ADR 1247 and its amendment; docs/design/deception-layer.md). It takes a
// client through the protocol up to authentication, records who came and what they tried, and
// refuses. It never grants a session, stores nothing but its metrics file, and opens no
// connection: the decoy role's nftables rule drops any connection its user starts.
//
// Configuration is the environment the decoy role writes; nothing about a goatnet is compiled in.
package main

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/signal"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

type config struct {
	kind       string
	key        []byte
	listen     []string
	banner     string
	metrics    string
	rate       float64
	burst      float64
	maxConns   int
	delay      time.Duration
	labelCap   int
	idle       time.Duration
	hostKeyTag string
}

func env(get func(string) string, name, def string) string {
	if v := strings.TrimSpace(get(name)); v != "" {
		return v
	}
	return def
}

func loadConfig(get func(string) string) (*config, error) {
	c := &config{kind: get("DECOY_KIND")}
	if c.kind != "ssh" && c.kind != "postgres" {
		return nil, fmt.Errorf("DECOY_KIND is %q; it is ssh or postgres", c.kind)
	}
	k, err := hex.DecodeString(get("GOAT_DECOY_RESPOND_KEY"))
	if err != nil || len(k) != 32 {
		return nil, errors.New("GOAT_DECOY_RESPOND_KEY must be 64 hex characters (decoy.py respond-key)")
	}
	c.key = k
	for _, a := range strings.Split(get("DECOY_LISTEN"), ",") {
		if a = strings.TrimSpace(a); a == "" {
			continue
		}
		host, port, err := net.SplitHostPort(a)
		if err != nil || net.ParseIP(host) == nil {
			return nil, fmt.Errorf("DECOY_LISTEN entry %q is not <address>:<port>", a)
		}
		if p, _ := strconv.Atoi(port); p < 1024 || p > 65535 {
			return nil, fmt.Errorf("DECOY_LISTEN port %s: a listener runs unprivileged, so its ports are 1024 to 65535", port)
		}
		c.listen = append(c.listen, a)
	}
	if len(c.listen) == 0 {
		return nil, errors.New("DECOY_LISTEN is empty: the role writes the drawn <address>:<port> list")
	}
	c.banner = get("DECOY_SSH_BANNER")
	if c.kind == "ssh" && !strings.HasPrefix(c.banner, "SSH-2.0-") {
		return nil, errors.New("DECOY_SSH_BANNER must start with SSH-2.0- (the role writes the drawn banner)")
	}
	c.metrics = get("DECOY_METRICS_FILE")
	num := func(name, def string) (float64, error) {
		v, err := strconv.ParseFloat(env(get, name, def), 64)
		if err != nil || v < 0 {
			return 0, fmt.Errorf("%s is not a non-negative number", name)
		}
		return v, nil
	}
	var v float64
	if c.rate, err = num("DECOY_RATE_PER_SECOND", "2"); err != nil {
		return nil, err
	}
	if c.burst, err = num("DECOY_RATE_BURST", "20"); err != nil {
		return nil, err
	}
	if v, err = num("DECOY_MAX_CONNS", "64"); err != nil {
		return nil, err
	}
	c.maxConns = max(1, int(v))
	if v, err = num("DECOY_REPLY_DELAY_MS", "3000"); err != nil {
		return nil, err
	}
	c.delay = time.Duration(v) * time.Millisecond
	if v, err = num("DECOY_METRICS_LABEL_CAP", "100"); err != nil {
		return nil, err
	}
	c.labelCap = max(1, int(v))
	c.idle = 60 * time.Second
	c.hostKeyTag, _, _ = net.SplitHostPort(c.listen[0])
	return c, nil
}

// state is in memory only: per-source pacing and the counters the metrics file reports.
type state struct {
	mu        sync.Mutex
	kind      string
	labelCap  int
	touches   uint64
	captures  uint64
	limited   uint64
	busy      uint64
	last      time.Time
	bySource  map[string]uint64
	buckets   map[string]*bucket
	writeLock sync.Mutex
}

type bucket struct {
	tokens float64
	at     time.Time
}

func newState(kind string, labelCap int) *state {
	return &state{kind: kind, labelCap: labelCap, bySource: map[string]uint64{}, buckets: map[string]*bucket{}}
}

// admit spends one token of source's bucket; false means over its rate.
func (s *state) admit(source string, rate, burst float64, now time.Time) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	b := s.buckets[source]
	if b == nil {
		if len(s.buckets) > 20000 {
			s.buckets = map[string]*bucket{}
		}
		b = &bucket{tokens: burst, at: now}
		s.buckets[source] = b
	}
	b.tokens = min(burst, b.tokens+now.Sub(b.at).Seconds()*rate)
	b.at = now
	if b.tokens < 1 {
		s.limited++
		return false
	}
	b.tokens--
	return true
}

func (s *state) touch(source string, captured bool, now time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.touches++
	if captured {
		s.captures++
	}
	s.last = now
	if _, ok := s.bySource[source]; !ok && len(s.bySource) >= s.labelCap {
		source = "other"
	}
	s.bySource[source]++
}

// The help texts match the responder's word for word: node-exporter merges a metric family that
// several files write only when their help texts agree.
func (s *state) render() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	var b strings.Builder
	k := s.kind
	last := 0.0
	if !s.last.IsZero() {
		last = float64(s.last.Unix())
	}
	fmt.Fprintf(&b, "# HELP goat_decoy_touches_total Uses of a decoy, by kind.\n# TYPE goat_decoy_touches_total counter\n")
	fmt.Fprintf(&b, "goat_decoy_touches_total{kind=%q} %d\n", k, s.touches)
	fmt.Fprintf(&b, "# HELP goat_decoy_source_touches_total Uses of a decoy by requesting address and kind.\n# TYPE goat_decoy_source_touches_total counter\n")
	srcs := make([]string, 0, len(s.bySource))
	for src := range s.bySource {
		srcs = append(srcs, src)
	}
	sort.Strings(srcs)
	for _, src := range srcs {
		fmt.Fprintf(&b, "goat_decoy_source_touches_total{source=%q,kind=%q} %d\n", src, k, s.bySource[src])
	}
	fmt.Fprintf(&b, "# HELP goat_decoy_captures_total Uses of a planted decoy credential at a decoy listener, by kind.\n# TYPE goat_decoy_captures_total counter\n")
	fmt.Fprintf(&b, "goat_decoy_captures_total{kind=%q} %d\n", k, s.captures)
	fmt.Fprintf(&b, "# HELP goat_decoy_kind_last_touch_timestamp_seconds Unix time of the newest touch of one kind; 0 when none.\n# TYPE goat_decoy_kind_last_touch_timestamp_seconds gauge\n")
	fmt.Fprintf(&b, "goat_decoy_kind_last_touch_timestamp_seconds{kind=%q} %.0f\n", k, last)
	fmt.Fprintf(&b, "# HELP goat_decoy_listener_ignored_total Connections a decoy listener did not count as a touch, by kind and reason.\n# TYPE goat_decoy_listener_ignored_total counter\n")
	fmt.Fprintf(&b, "goat_decoy_listener_ignored_total{kind=%q,reason=\"limited\"} %d\n", k, s.limited)
	fmt.Fprintf(&b, "goat_decoy_listener_ignored_total{kind=%q,reason=\"busy\"} %d\n", k, s.busy)
	fmt.Fprintf(&b, "# HELP goat_decoy_listener_up 1 while a decoy listener runs, by kind.\n# TYPE goat_decoy_listener_up gauge\n")
	fmt.Fprintf(&b, "goat_decoy_listener_up{kind=%q} 1\n", k)
	return b.String()
}

// writeMetrics rewrites the file in place: the role creates it for the listener's user in a
// directory that belongs to root, so a rename is not possible.
func (s *state) writeMetrics(path string) {
	if path == "" {
		return
	}
	s.writeLock.Lock()
	defer s.writeLock.Unlock()
	if err := os.WriteFile(path, []byte(s.render()), 0o644); err != nil {
		emit(map[string]any{"event": "decoy_metrics_error", "error": err.Error()})
	}
}

var (
	emitMu  sync.Mutex
	emitOut io.Writer = os.Stdout
)

// emit writes one JSON line to standard output, which the journal keeps.
func emit(rec map[string]any) {
	emitMu.Lock()
	defer emitMu.Unlock()
	line, _ := json.Marshal(rec)
	emitOut.Write(append(line, '\n'))
}

type server struct {
	cfg   *config
	st    *state
	slots chan struct{}
	serve func(net.Conn, string)
}

func sourceOf(c net.Conn) string {
	if a, ok := c.RemoteAddr().(*net.TCPAddr); ok {
		return a.IP.String()
	}
	return c.RemoteAddr().String()
}

func (s *server) handle(c net.Conn) {
	defer c.Close()
	src := sourceOf(c)
	// One connection's fault ends that connection, never the listener serving every other.
	defer func() {
		if r := recover(); r != nil {
			emit(map[string]any{"event": "decoy_connection_error", "decoy_kind": s.cfg.kind, "source": src, "error": fmt.Sprint(r)})
		}
	}()
	if !s.st.admit(src, s.cfg.rate, s.cfg.burst, time.Now()) {
		return
	}
	select {
	case s.slots <- struct{}{}:
		defer func() { <-s.slots }()
	default:
		s.st.mu.Lock()
		s.st.busy++
		s.st.mu.Unlock()
		return
	}
	_ = c.SetDeadline(time.Now().Add(s.cfg.idle))
	s.serve(c, src)
}

// listen binds addr, retrying while the address is not yet on the host (the mesh interface comes
// up after the unit may start).
func listen(addr string) net.Listener {
	for {
		l, err := net.Listen("tcp", addr)
		if err == nil {
			return l
		}
		emit(map[string]any{"event": "decoy_listen_retry", "listen": addr, "error": err.Error()})
		time.Sleep(5 * time.Second)
	}
}

func main() {
	cfg, err := loadConfig(os.Getenv)
	if err != nil {
		fmt.Fprintln(os.Stderr, "goat-decoy-listen:", err)
		os.Exit(2)
	}
	st := newState(cfg.kind, cfg.labelCap)
	srv := &server{cfg: cfg, st: st, slots: make(chan struct{}, cfg.maxConns)}
	switch cfg.kind {
	case "ssh":
		h, err := newSSH(cfg, st)
		if err != nil {
			fmt.Fprintln(os.Stderr, "goat-decoy-listen:", err)
			os.Exit(2)
		}
		srv.serve = h.serve
	case "postgres":
		srv.serve = (&pgDecoy{cfg: cfg, st: st}).serve
	}
	st.writeMetrics(cfg.metrics)
	go func() {
		for range time.Tick(15 * time.Second) {
			st.writeMetrics(cfg.metrics)
		}
	}()
	for _, a := range cfg.listen {
		go func(a string) {
			l := listen(a)
			emit(map[string]any{"event": "decoy_listener_start", "decoy_kind": cfg.kind, "listen": a})
			for {
				c, err := l.Accept()
				if err != nil {
					time.Sleep(100 * time.Millisecond)
					continue
				}
				go srv.handle(c)
			}
		}(a)
	}
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	<-sig
}

// touchRecord is one touch, written once when the connection ends.
func touchRecord(kind, source string, started time.Time, extra map[string]any) map[string]any {
	rec := map[string]any{
		"ts":          float64(started.UnixMilli()) / 1000,
		"event":       "decoy_touch",
		"decoy_kind":  kind,
		"source":      source,
		"duration_ms": time.Since(started).Milliseconds(),
	}
	for k, v := range extra {
		rec[k] = v
	}
	return rec
}

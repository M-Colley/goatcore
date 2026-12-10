//go:build ignore

// A stand-in for NetBird's management HTTP API, serving JSON files under its
// directory at their paths (the query string is ignored). The id console's
// reads for a hold release and for the reactivation queue, GET /api/peers and
// GET /api/groups (ops/goat-id-console/internal/meshstate), take the files a
// scenario writes (live_peer in ../admin-stores.sh). A GET of <list>/<id>,
// where <list> is a file holding a JSON array, answers the element with that
// id, as NetBird answers GET /api/groups/<id>.
//
// Given a third argument, a file, it records every POST, PUT and DELETE there,
// one JSON line {"method", "path", "body"} each, and answers it with the body
// it was sent and, for a POST, an id: it writes nothing else. The NetBird
// tools' refusals off the hub use this (scenarios/netbird-c5-tools-off-hub-refused.sh).
// Without it, a write is answered 405.
//
// It is not built in place (hence the build constraint): admin-stores.sh builds
// it, without that line, with the portal's Go image.
//
//	netbird-api-standin <directory> <listen address> [write log]
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"sync"
	"time"
)

type standin struct {
	dir      string
	writeLog string
	mu       sync.Mutex
	n        int
}

func (s *standin) file(p string) string {
	return filepath.Join(s.dir, filepath.FromSlash(path.Clean("/"+p)))
}

func answer(w http.ResponseWriter, code int, body []byte) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_, _ = w.Write(body)
}

func (s *standin) get(w http.ResponseWriter, r *http.Request) {
	if b, err := os.ReadFile(s.file(r.URL.Path)); err == nil {
		answer(w, http.StatusOK, b)
		return
	}
	// <list>/<id>: the element of the list with that id.
	parent, id := path.Split(path.Clean(r.URL.Path))
	b, err := os.ReadFile(s.file(parent))
	if err != nil {
		answer(w, http.StatusNotFound, []byte(`{"message":"not found"}`))
		return
	}
	var items []map[string]any
	if json.Unmarshal(b, &items) == nil {
		for _, it := range items {
			if fmt.Sprint(it["id"]) == id {
				out, _ := json.Marshal(it)
				answer(w, http.StatusOK, out)
				return
			}
		}
	}
	answer(w, http.StatusNotFound, []byte(`{"message":"not found"}`))
}

func (s *standin) write(w http.ResponseWriter, r *http.Request) {
	if s.writeLog == "" {
		answer(w, http.StatusMethodNotAllowed, []byte(`{"message":"read-only stand-in"}`))
		return
	}
	raw, err := io.ReadAll(r.Body)
	if err != nil {
		answer(w, http.StatusBadRequest, []byte(`{"message":"unreadable body"}`))
		return
	}
	body := map[string]any{}
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &body); err != nil {
			answer(w, http.StatusBadRequest, []byte(`{"message":"body is not a JSON object"}`))
			return
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	line, _ := json.Marshal(map[string]any{"method": r.Method, "path": r.URL.Path, "body": body})
	f, err := os.OpenFile(s.writeLog, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err == nil {
		_, err = f.Write(append(line, '\n'))
		if cerr := f.Close(); err == nil {
			err = cerr
		}
	}
	if err != nil {
		answer(w, http.StatusInternalServerError, []byte(`{"message":"write log not writable"}`))
		return
	}
	if r.Method == http.MethodPost {
		s.n++
		body["id"] = fmt.Sprintf("standin-%d", s.n)
	}
	out, _ := json.Marshal(body)
	answer(w, http.StatusOK, out)
}

func main() {
	if len(os.Args) != 3 && len(os.Args) != 4 {
		log.Fatal("usage: netbird-api-standin <directory> <listen address> [write log]")
	}
	s := &standin{dir: os.Args[1]}
	if len(os.Args) == 4 {
		s.writeLog = os.Args[3]
	}
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodGet, http.MethodHead:
			s.get(w, r)
		case http.MethodPost, http.MethodPut, http.MethodDelete:
			s.write(w, r)
		default:
			answer(w, http.StatusMethodNotAllowed, []byte(`{"message":"method not allowed"}`))
		}
	})
	srv := &http.Server{Addr: os.Args[2], Handler: h, ReadHeaderTimeout: 5 * time.Second}
	log.Fatal(srv.ListenAndServe())
}

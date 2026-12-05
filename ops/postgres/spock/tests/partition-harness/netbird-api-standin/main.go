//go:build ignore

// A stand-in for the two NetBird management API reads the id console makes
// for a hold release and for the reactivation queue: GET /api/peers and
// GET /api/groups (ops/goat-id-console/internal/meshstate). It serves the
// files under its directory at their paths, so a scenario sets the live mesh
// state the console reads by writing those files (live_peer in ../admin-stores.sh).
// It is not built in place (hence the build constraint): admin-stores.sh builds
// it, without that line, with the portal's Go image.
//
//	netbird-api-standin <directory> <listen address>
package main

import (
	"log"
	"net/http"
	"os"
	"time"
)

func main() {
	if len(os.Args) != 3 {
		log.Fatal("usage: netbird-api-standin <directory> <listen address>")
	}
	srv := &http.Server{Addr: os.Args[2], Handler: http.FileServer(http.Dir(os.Args[1])), ReadHeaderTimeout: 5 * time.Second}
	log.Fatal(srv.ListenAndServe())
}

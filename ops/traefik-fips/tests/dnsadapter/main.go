// dnsadapter is the lab DNS provider of ops/traefik-fips/tests/probe.sh. It
// takes the requests of lego's httpreq DNS provider (POST /present and
// /cleanup with {"fqdn", "value"}) and sets or clears that TXT record on
// pebble-challtestsrv, which answers the lab ACME server's DNS-01 lookup.
//
// Usage: CHALLTESTSRV=http://challtestsrv:8055 dnsadapter  (listens on :8080)
package main

import (
	"bytes"
	"encoding/json"
	"log"
	"net/http"
	"os"
)

func main() {
	target := os.Getenv("CHALLTESTSRV")
	if target == "" {
		log.Fatal("dnsadapter: set CHALLTESTSRV to the challtestsrv management URL")
	}
	http.HandleFunc("/present", relay(target+"/set-txt", true))
	http.HandleFunc("/cleanup", relay(target+"/clear-txt", false))
	log.Print("dnsadapter: listening on :8080")
	log.Fatal(http.ListenAndServe(":8080", nil))
}

func relay(url string, withValue bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		var in struct {
			FQDN  string `json:"fqdn"`
			Value string `json:"value"`
		}
		if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		out := map[string]string{"host": in.FQDN}
		if withValue {
			out["value"] = in.Value
		}
		body, err := json.Marshal(out)
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		resp, err := http.Post(url, "application/json", bytes.NewReader(body))
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadGateway)
			return
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			http.Error(w, "challtestsrv: "+resp.Status, http.StatusBadGateway)
			return
		}
		log.Printf("dnsadapter: %s %s", r.URL.Path, in.FQDN)
	}
}

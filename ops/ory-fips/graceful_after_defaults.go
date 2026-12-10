// Added to package github.com/ory/graceful by ops/ory-fips/graceful-patch.sh,
// which the Dockerfile runs on the module each program requires, with a call
// at the end of WithDefaults:
//
//	if AfterDefaults != nil {
//		AfterDefaults(srv)
//	}
//
// Kratos and Hydra build every HTTP server through WithDefaults, so a function
// set here by package main sees each server once its TLS defaults are set.

package graceful

import "net/http"

// AfterDefaults, when set, is called by WithDefaults with the server it returns.
var AfterDefaults func(*http.Server)

package ca

import (
	"flag"
	"fmt"
	"os"
	"strings"
)

const (
	// DevelopmentIDPrefix starts the id of every CA `ca-init --mode dev` makes.
	DevelopmentIDPrefix = "dev-"
	// RungEnv names the variable a play or a driver hands a signing tool the
	// goatnet's goatnet_rung in (ADR 1282).
	RungEnv = "GOATNET_RUNG"
	// productionRung is the goatnet_rung of a production goatnet.
	productionRung = "prod"
)

// RungFlag registers --goatnet-rung, which defaults to RungEnv, so a tool
// another program starts (the portal starts cert-sign) gets the rung too.
func RungFlag(fs *flag.FlagSet) *string {
	return fs.String("goatnet-rung", os.Getenv(RungEnv),
		"The goatnet_rung of the goatnet this CA signs for: dev, preprod, prod or lab. On prod a development CA is refused (GB-696). Defaults to $"+RungEnv+"; empty: not declared, nothing is refused.")
}

// RefuseDevelopmentCA returns an error when rung is production and the CA is a
// development one: its id starts with DevelopmentIDPrefix, or its private key
// is an age file (keyInFile), which only `ca-init --mode dev` makes. A rung
// outside the four ADR 1282 names is an error too, so a misspelled "prod" does
// not switch the refusal off.
func RefuseDevelopmentCA(rung, caID string, keyInFile bool) error {
	switch rung = strings.TrimSpace(rung); rung {
	case "", "dev", "preprod", "lab":
		return nil
	case productionRung:
	default:
		return fmt.Errorf("goatnet_rung %q is not one of dev, preprod, prod or lab", rung)
	}
	var why string
	switch {
	case strings.HasPrefix(caID, DevelopmentIDPrefix):
		why = fmt.Sprintf("its id starts with %q", DevelopmentIDPrefix)
	case keyInFile:
		why = "its private key is a file, not a key held in hardware"
	default:
		return nil
	}
	return fmt.Errorf("GB-696: CA %q is a development CA (%s) and this goatnet declares goatnet_rung: prod. Make a production CA (ca-init --mode prod) and name it in the goatnet's configuration", caID, why)
}

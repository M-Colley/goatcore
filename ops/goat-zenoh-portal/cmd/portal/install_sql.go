package main

import (
	"errors"
	"flag"
	"fmt"
	"io"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// cmdInstallSQL prints the SQL that installs this build's registry schema
// (registry.InstallScript), with --schema into that schema of a database shared
// with goat's other admin stores (registry.InstallScriptIn, ADR 1296), or with
// --schema-version the version it installs.
// It opens no database and reads no secret: goat-zenoh-portal-store runs it in
// a container with no network and pipes the script to psql itself.
func cmdInstallSQL(args []string, out io.Writer) error {
	fs := flag.NewFlagSet("install-sql", flag.ContinueOnError)
	owner := fs.String("owner", "", "the role that owns the schema; it cannot log in")
	login := fs.String("login", "", "the portal's database login")
	onlyVersion := fs.Bool("schema-version", false, "print the schema version this build installs, and nothing else")
	upto := fs.Int("upto", 0, "stop after this schema version (the SQLite import's version 1 database)")
	schema := fs.String("schema", "", "install into this schema of a shared database, not the database's public schema")
	if err := fs.Parse(args); err != nil {
		return err
	}
	if fs.NArg() > 0 {
		return fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if *onlyVersion {
		if *owner != "" || *login != "" || *upto != 0 || *schema != "" {
			return errors.New("--schema-version takes no other flag")
		}
		_, err := fmt.Fprintln(out, registry.SchemaVersion())
		return err
	}
	var script string
	var err error
	switch {
	case *schema != "" && *upto != 0:
		return errors.New("--schema and --upto are not taken together: the SQLite import fills a database of its own")
	case *schema != "":
		script, err = registry.InstallScriptIn(*owner, *login, *schema)
	case *upto != 0:
		script, err = registry.InstallScriptUpTo(*owner, *login, *upto)
	default:
		script, err = registry.InstallScript(*owner, *login)
	}
	if err != nil {
		return err
	}
	_, err = io.WriteString(out, script)
	return err
}

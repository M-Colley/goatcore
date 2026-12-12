// SPDX-License-Identifier: Apache-2.0

package main

import (
	"fmt"
	"net"
	"time"

	"github.com/jackc/pgx/v5/pgproto3"
)

// pgDecoy answers the PostgreSQL startup and authentication exchange (protocol 3.0) and refuses.
// It asks for a clear-text password, which libpq and the common drivers send unless the client
// insists on SCRAM, so the record holds the password that was tried.
type pgDecoy struct {
	cfg *config
	st  *state
}

func (d *pgDecoy) serve(c net.Conn, src string) {
	started := time.Now()
	be := pgproto3.NewBackend(c, c)
	extra := map[string]any{}
	touched := false
	defer func() {
		if !touched {
			return
		}
		captured, _ := extra["capture"].(bool)
		d.st.touch(src, captured, time.Now())
		emit(touchRecord("postgres", src, started, extra))
		d.st.writeMetrics(d.cfg.metrics)
	}()
	for range 3 { // an SSL request, a GSS request, then the startup message
		msg, err := be.ReceiveStartupMessage()
		if err != nil {
			return
		}
		switch m := msg.(type) {
		case *pgproto3.SSLRequest:
			touched = true
			extra["ssl_requested"] = true
			if _, err := c.Write([]byte("N")); err != nil {
				return
			}
		case *pgproto3.GSSEncRequest:
			touched = true
			if _, err := c.Write([]byte("N")); err != nil {
				return
			}
		case *pgproto3.CancelRequest:
			touched = true
			extra["cancel_request"] = true
			return
		case *pgproto3.StartupMessage:
			touched = true
			user := m.Parameters["user"]
			extra["user"] = user
			extra["database"] = m.Parameters["database"]
			if app := m.Parameters["application_name"]; app != "" {
				extra["application_name"] = app
			}
			extra["protocol_version"] = fmt.Sprintf("%d.%d", m.ProtocolVersion>>16, m.ProtocolVersion&0xffff)
			be.Send(&pgproto3.AuthenticationCleartextPassword{})
			if err := be.Flush(); err != nil {
				return
			}
			if err := be.SetAuthType(pgproto3.AuthTypeCleartextPassword); err != nil {
				return
			}
			reply, err := be.Receive()
			if err != nil {
				return
			}
			if pw, ok := reply.(*pgproto3.PasswordMessage); ok {
				extra["password"] = pw.Password
				if isMarked(d.cfg.key, pw.Password) {
					extra["capture"] = true
				}
			}
			time.Sleep(d.cfg.delay)
			be.Send(&pgproto3.ErrorResponse{
				Severity: "FATAL", SeverityUnlocalized: "FATAL", Code: "28P01",
				Message: fmt.Sprintf("password authentication failed for user %q", user),
				File:    "auth.c", Line: 323, Routine: "auth_failed",
			})
			_ = be.Flush()
			return
		default:
			return
		}
	}
}

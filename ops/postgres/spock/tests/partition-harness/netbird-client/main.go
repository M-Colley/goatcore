//go:build ignore

// A NetBird peer for the partition harness, reduced to what management sees
// of a client: it registers with a setup key and holds the management Sync
// stream, and records each network map it receives. It needs no TUN device,
// no WireGuard interface and no privilege: management's side of enrolment and
// of every network map push is gRPC, which this speaks through NetBird's own
// management client (shared/management/client) at the pinned NetBird commit.
//
// It is not built in place (hence the build constraint): netbird-client.sh
// copies it, without that line, into a checkout of NetBird at the commit
// ops/netbird/Dockerfile builds management from, as cmd/harness-nbc, and
// builds it there with that Dockerfile's Go image.
//
//	harness-nbc <management addr> <setup key> <name> <state file>
//
// A map is accepted as the client accepts it (client/internal/engine.go,
// updateNetworkMap): one whose serial is below the serial already held is
// ignored; any other becomes the held map. The state file is rewritten
// (whole, by rename) after every Sync message that carries a network map:
//
//	{"key": "<wireguard public key>", "ip": "100.64.0.9/16", "serial": 7, "peers": 1, "received": 3, "ignored": 0,
//	 "last_received_serial": 7}
//
// serial and peers are the held map's serial and remote peer count; received
// counts every map, ignored the ones below the held serial.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"

	log "github.com/sirupsen/logrus"
	"golang.zx2c4.com/wireguard/wgctrl/wgtypes"

	"github.com/netbirdio/netbird/client/system"
	mgm "github.com/netbirdio/netbird/shared/management/client"
	"github.com/netbirdio/netbird/shared/management/proto"
)

type state struct {
	Key                string `json:"key"`
	IP                 string `json:"ip"`
	Serial             uint64 `json:"serial"`
	Peers              int    `json:"peers"`
	Received           int    `json:"received"`
	Ignored            int    `json:"ignored"`
	LastReceivedSerial uint64 `json:"last_received_serial"`
}

func write(path string, st state) error {
	b, err := json.Marshal(st)
	if err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), ".nbc-*")
	if err != nil {
		return err
	}
	if _, err := tmp.Write(append(b, '\n')); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), path)
}

func main() {
	if len(os.Args) != 5 {
		fmt.Fprintln(os.Stderr, "usage: harness-nbc <management addr> <setup key> <name> <state file>")
		os.Exit(2)
	}
	addr, setupKey, name, path := os.Args[1], os.Args[2], os.Args[3], os.Args[4]
	log.SetLevel(log.WarnLevel)

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	key, err := wgtypes.GeneratePrivateKey()
	if err != nil {
		fmt.Fprintf(os.Stderr, "generate key: %v\n", err)
		os.Exit(1)
	}
	c, err := mgm.NewClient(ctx, addr, key, false)
	if err != nil {
		fmt.Fprintf(os.Stderr, "connect %s: %v\n", addr, err)
		os.Exit(1)
	}
	defer c.Close()

	info := &system.Info{Hostname: name, GoOS: "linux", OS: "linux", Platform: "harness", Kernel: "harness",
		NetbirdVersion: "harness"}
	resp, err := c.Register(setupKey, "", info, nil, nil)
	if err != nil {
		fmt.Fprintf(os.Stderr, "register %s with its setup key: %v\n", name, err)
		os.Exit(1)
	}
	st := state{}
	if pc := resp.GetPeerConfig(); pc != nil {
		st.IP = pc.GetAddress()
	}
	st.Key = key.PublicKey().String()
	if err := write(path, st); err != nil {
		fmt.Fprintf(os.Stderr, "write %s: %v\n", path, err)
		os.Exit(1)
	}
	fmt.Printf("registered %s ip=%s key=%s\n", name, st.IP, st.Key)

	err = c.Sync(ctx, func(context.Context) *system.Info { return info }, func(msg *proto.SyncResponse) error {
		nm := msg.GetNetworkMap()
		if nm == nil {
			return nil
		}
		serial := nm.GetSerial()
		st.Received++
		st.LastReceivedSerial = serial
		if st.Serial > serial {
			st.Ignored++
			fmt.Printf("map serial=%d ignored (holding %d)\n", serial, st.Serial)
		} else {
			st.Serial = serial
			st.Peers = len(nm.GetRemotePeers())
			fmt.Printf("map serial=%d peers=%d accepted\n", serial, st.Peers)
		}
		return write(path, st)
	})
	if err != nil && ctx.Err() == nil {
		fmt.Fprintf(os.Stderr, "sync: %v\n", err)
		os.Exit(1)
	}
}

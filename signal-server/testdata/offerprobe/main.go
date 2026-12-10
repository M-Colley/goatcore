// offerprobe drives two NetBird peers through a signal server with NetBird's
// own signal client: each connects its stream under its WireGuard public key,
// peer A sends peer B an OFFER, and B answers with an ANSWER. The client
// encrypts each message for the remote peer, as a NetBird client does.
//
// Usage: offerprobe <host:port>
// Output: one line per step; exit 0 when both messages arrived intact.
//
// It is outside the signal-server module (testdata is skipped by ./...):
// signal-server.yml builds it in a scratch module against NetBird v0.85.0 and
// runs it against the image under GODEBUG=fips140=only.
package main

import (
	"context"
	"fmt"
	"os"
	"time"

	client "github.com/netbirdio/netbird/shared/signal/client"
	"github.com/netbirdio/netbird/shared/signal/proto"
	"golang.zx2c4.com/wireguard/wgctrl/wgtypes"
)

func die(f string, a ...any) {
	fmt.Printf("FAIL "+f+"\n", a...)
	os.Exit(1)
}

type peer struct {
	key wgtypes.Key
	c   *client.GrpcClient
	in  chan *proto.Message
}

func connect(ctx context.Context, addr, name string) *peer {
	k, err := wgtypes.GeneratePrivateKey()
	if err != nil {
		die("%s key: %v", name, err)
	}
	c, err := client.NewClient(ctx, addr, k, false)
	if err != nil {
		die("%s dial: %v", name, err)
	}
	p := &peer{key: k, c: c, in: make(chan *proto.Message, 4)}
	go func() {
		_ = c.Receive(ctx, func(m *proto.Message) error { p.in <- m; return nil })
	}()
	wctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	c.WaitStreamConnected(wctx)
	if !c.StreamConnected() {
		die("%s stream did not connect", name)
	}
	fmt.Printf("ok %s stream connected as %s\n", name, k.PublicKey())
	return p
}

func exchange(ctx context.Context, from, to *peer, t proto.Body_Type, payload string) {
	err := from.c.Send(&proto.Message{
		Key:       from.key.PublicKey().String(),
		RemoteKey: to.key.PublicKey().String(),
		Body:      &proto.Body{Type: t, Payload: payload},
	})
	if err != nil {
		die("send %s: %v", t, err)
	}
	select {
	case m := <-to.in:
		if m.GetBody().GetType() != t || m.GetBody().GetPayload() != payload || m.GetKey() != from.key.PublicKey().String() {
			die("%s arrived altered: %v", t, m)
		}
		fmt.Printf("ok %s delivered and decrypted\n", t)
	case <-time.After(10 * time.Second):
		die("%s not delivered", t)
	case <-ctx.Done():
		die("%s: %v", t, ctx.Err())
	}
}

func main() {
	if len(os.Args) != 2 {
		die("usage: offerprobe <host:port>")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	a := connect(ctx, os.Args[1], "peer-a")
	b := connect(ctx, os.Args[1], "peer-b")
	exchange(ctx, a, b, proto.Body_OFFER, "offer-"+time.Now().Format(time.RFC3339Nano))
	exchange(ctx, b, a, proto.Body_ANSWER, "answer-"+time.Now().Format(time.RFC3339Nano))
	fmt.Println("PASS peers exchanged an offer and an answer")
}

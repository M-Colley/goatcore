package registry_test

import (
	"bytes"
	"errors"
	"io"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// A schema row carries its bytes (design island-mode-multi-writer.md §5 B4),
// so a site that holds the row by replication can read them; a row from
// before the bytes moved into the row is read from its file.
func TestSchemaBytesAreInTheRow(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "numbat", DisplayName: "Numbat", APIKeyHash: "h", APIKeySHA256: "d0"}); err != nil {
		t.Fatal(err)
	}
	topicID, err := r.CreateTopic(ctx, &registry.Topic{VendorPrefix: "numbat", KeyPattern: "numbat/track/v1", Format: "json"})
	if err != nil {
		t.Fatal(err)
	}
	body := []byte("schema body")
	if _, err := r.InsertSchema(ctx, &registry.TopicSchema{
		TopicID: topicID, Version: "v1", Compatibility: "none", Format: "xsd",
		FilePath: "1/v1.xsd", SizeBytes: int64(len(body)), SHA256: "x", UploadedBy: "numbat", Content: body,
	}); err != nil {
		t.Fatal(err)
	}
	noFile := func(string) (io.ReadCloser, error) { return nil, errors.New("no file at this site") }

	row, err := r.GetSchemaByTopicVersion(ctx, topicID, "v1")
	if err != nil {
		t.Fatal(err)
	}
	if got, err := row.Body(noFile); err != nil || !bytes.Equal(got, body) {
		t.Fatalf("Body of an uploaded row with no file: %q, %v; want %q from the row", got, err, body)
	}
	rows, err := r.ListSchemasByTopic(ctx, topicID)
	if err != nil || len(rows) != 1 || !bytes.Equal(rows[0].Content, body) {
		t.Fatalf("ListSchemasByTopic: %d rows, %v; want one row carrying its bytes", len(rows), err)
	}

	// A row written before the bytes were in the row reads its file.
	if _, err := r.DB().ExecContext(ctx, `UPDATE topic_schemas SET content = NULL WHERE topic_id = $1`, topicID); err != nil {
		t.Fatal(err)
	}
	row, err = r.GetSchemaByTopicVersion(ctx, topicID, "v1")
	if err != nil {
		t.Fatal(err)
	}
	fromFile := func(p string) (io.ReadCloser, error) { return io.NopCloser(strings.NewReader("file " + p)), nil }
	if got, err := row.Body(fromFile); err != nil || string(got) != "file 1/v1.xsd" {
		t.Fatalf("Body of a row without bytes: %q, %v; want the file's", got, err)
	}
	if _, err := row.Body(noFile); err == nil {
		t.Fatal("Body of a row without bytes and without its file: no error")
	}
}

package registry_test

import (
	"context"
	"testing"
)

// A schema version two sites uploaded with different bytes while cut off is in
// the resolution queue. Its id is derived from (topic_id, version), so on heal
// Spock keeps one row by last write and records the other in spock.resolutions
// as insert_exists, with both rows as JSON (relname <schema>.topic_schemas).
// The queue names the sha256 kept and the one replaced; two uploads of the
// same bytes replace nothing and are not listed.
func TestQueueListsASchemaVersionUploadedTwiceWithDifferentBytes(t *testing.T) {
	r := openQueue(t)
	ctx := t.Context()
	for _, q := range []string{
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.resolutions (relname text, conflict_type text, conflict_resolution text,
			local_tuple text, remote_tuple text, remote_origin integer, log_time timestamptz)`,
	} {
		if _, err := r.DB().ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() { _, _ = r.DB().ExecContext(context.Background(), `DROP SCHEMA IF EXISTS spock CASCADE`) })
	row := func(version, sha string) string {
		return `{"id": 7, "topic_id": 41, "version": "` + version + `", "sha256": "` + sha + `"}`
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO spock.resolutions
		(relname, conflict_type, conflict_resolution, local_tuple, remote_tuple, remote_origin, log_time) VALUES
		(current_schema() || '.topic_schemas', 'insert_exists', 'apply_remote', $1, $2, 1, now()),
		(current_schema() || '.topic_schemas', 'insert_exists', 'keep_local', $3, $4, 1, now()),
		(current_schema() || '.topic_schemas', 'insert_exists', 'apply_remote', $5, $5, 1, now())`,
		row("v2", "aaaa"), row("v2", "bbbb"), row("v3", "cccc"), row("v3", "dddd"), row("v4", "eeee")); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct{ value, want string }{
		{"41,v2", "collision version v2 uploaded at two sites with different bytes: sha256 bbbb kept, aaaa replaced; upload the replaced bytes as a new version"},
		{"41,v3", "collision version v3 uploaded at two sites with different bytes: sha256 cccc kept, dddd replaced; upload the replaced bytes as a new version"},
	} {
		if got := queue(t, r, "topic_schemas", c.value); len(got) != 1 || got[0] != c.want {
			t.Fatalf("queue for schema version %s = %q, want one %q", c.value, got, c.want)
		}
	}
	if got := queue(t, r, "topic_schemas", "41,v4"); len(got) != 0 {
		t.Fatalf("queue for a version uploaded twice with the same bytes = %q, want none", got)
	}
}

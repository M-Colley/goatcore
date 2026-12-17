package api

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/decoder"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/protocompile"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/schemastore"
)

// Block 85 — portal-driven schema publishing.
//
// Three endpoints land here:
//
//   POST   /api/vendors/{vendor}/topics/{id}/schemas
//   GET    /api/vendors/{vendor}/topics/{id}/schemas
//   GET    /api/schemas/{key...}   (catch-all; resolves key_pattern → topic)
//
// The store is a Store (filesystem) injected at Server construction; the
// registry table that pairs with it is topic_schemas.
//
// Design memo: docs/design/portal-schema-publishing.md.

// --- Upload ----------------------------------------------------------

var (
	matchSchemaFormat   = problemRecovery{"match_topic_format", "Upload a schema that defines the expected name. If the topic format is wrong, update it before retrying."}
	correctSchemaFile   = problemRecovery{"correct_schema_file", "Fix the reported error, then upload the corrected file."}
	reviewSchemaVersion = problemRecovery{"review_schema_version", "View the existing version, or choose a new version number for this file."}
	selectSchemaVersion = problemRecovery{"select_schema_version", "Choose an available version, or upload the schema you need."}
	checkTopicKey       = problemRecovery{"review_topic_key", "Check the topic key and confirm you selected the right organization."}
)

const topicNotFoundInOrg = "The selected organization has no topic with that key."

func writeInvalidSchemaFile(w http.ResponseWriter, code, summary string, err error) {
	writeRecoverableError(w, http.StatusBadRequest, code, summary+" "+err.Error(), correctSchemaFile,
		fieldError{Field: "file", Code: code, Message: "Choose a corrected schema file."})
}

func writeSchemaFormatMismatch(w http.ResponseWriter, kind, name string, found []string) {
	detail := fmt.Sprintf("This topic expects a %s named %q. The uploaded file does not define it.", kind, name)
	if len(found) > 0 {
		shown := min(5, len(found))
		detail += " The file defines " + strings.Join(found[:shown], ", ")
		if shown < len(found) {
			detail += fmt.Sprintf(" and %d more", len(found)-shown)
		}
		detail += "."
	}
	writeRecoverableError(w, http.StatusUnprocessableEntity, "format_mismatch", detail, matchSchemaFormat,
		fieldError{Field: "file", Code: "format_mismatch", Message: fmt.Sprintf("Choose a file that defines %q.", name)})
}

// schemaEntry is the JSON shape returned for any topic_schemas row.
type schemaEntry struct {
	ID            int64  `json:"id"`
	TopicID       int64  `json:"topic_id"`
	Version       string `json:"version"`
	Compatibility string `json:"compatibility"`
	Format        string `json:"format"`
	SizeBytes     int64  `json:"size_bytes"`
	SHA256        string `json:"sha256"`
	UploadedAt    int64  `json:"uploaded_at"`
	UploadedBy    string `json:"uploaded_by"`
	FetchURL      string `json:"fetch_url"`
}

func schemaToEntry(s *registry.TopicSchema, fetchURL string) schemaEntry {
	return schemaEntry{
		ID:            s.ID,
		TopicID:       s.TopicID,
		Version:       s.Version,
		Compatibility: s.Compatibility,
		Format:        s.Format,
		SizeBytes:     s.SizeBytes,
		SHA256:        s.SHA256,
		UploadedAt:    s.UploadedAt,
		UploadedBy:    s.UploadedBy,
		FetchURL:      fetchURL,
	}
}

// uploadSchema handles POST /api/vendors/{vendor}/topics/{id}/schemas.
// Multipart form fields:
//
//	file          — the schema body (.fds or .proto)
//	version       — vendor-supplied version label ^v\d+$
//	compatibility — backward | forward | none
//	format        — protobuf-fds | protobuf-source
//
// When format=protobuf-source, the .proto bytes are compiled in-process
// via internal/protocompile and persisted as a FileDescriptorSet under
// the existing protobuf-fds on-disk layout. Single-file source with
// google/protobuf/* well-known-types imports only; multi-file source
// continues to use the protobuf-fds path. Closes F-158.
//
// Auth: operator-or-matching-vendor (wired via scopedHandler in server.go).
// Body cap: schemastore.MaxFileSize (1 MiB).
func (s *Server) uploadSchema(w http.ResponseWriter, r *http.Request) {
	if s.schemas == nil {
		writeError(w, http.StatusServiceUnavailable, "config", "schema store not configured")
		return
	}
	vendor := r.PathValue("vendor")
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil {
		writeError(w, http.StatusBadRequest, "decode", "id must be integer")
		return
	}

	// Cap the request body well above MaxFileSize to allow for the
	// multipart envelope overhead. The schemastore enforces the real cap
	// per-file.
	r.Body = http.MaxBytesReader(w, r.Body, schemastore.MaxFileSize+(1<<15))
	if err := r.ParseMultipartForm(schemastore.MaxFileSize); err != nil {
		writeError(w, http.StatusBadRequest, "decode", "multipart parse: "+err.Error())
		return
	}

	version := strings.TrimSpace(r.FormValue("version"))
	compatibility := strings.TrimSpace(r.FormValue("compatibility"))
	format := strings.TrimSpace(r.FormValue("format"))
	if format == "" {
		format = "protobuf-fds"
	}
	if compatibility == "" {
		compatibility = "none"
	}
	var fields []fieldError
	for _, field := range []struct {
		name string
		err  error
	}{
		{"version", registry.ValidSchemaVersion(version)},
		{"format", registry.ValidSchemaFormat(format)},
		{"compatibility", registry.ValidCompatibility(compatibility)},
	} {
		if field.err != nil {
			fields = append(fields, fieldError{Field: field.name, Code: "invalid_value", Message: field.err.Error()})
		}
	}
	if len(fields) != 0 {
		writeRecoverableError(w, http.StatusBadRequest, "validate", "Some upload settings are invalid.",
			problemRecovery{"correct_fields", "Fix the marked settings, then upload the schema again."}, fields...)
		return
	}

	file, fileHdr, err := r.FormFile("file")
	if err != nil {
		writeError(w, http.StatusBadRequest, "decode", "missing 'file' form field")
		return
	}
	defer file.Close()
	if fileHdr.Size > schemastore.MaxFileSize {
		writeError(w, http.StatusRequestEntityTooLarge, "too_large", schemastore.ErrTooLarge.Error())
		return
	}

	// Read the body into memory (already capped at MaxFileSize above).
	// Keeping it in a buffer lets us compile protobuf-source uploads
	// before handing the resulting bytes to schemastore.Write via a
	// bytes.Reader. Read cap = MaxFileSize+1 so a body that grew past
	// fileHdr.Size between header and stream surfaces as too_large.
	bodyBytes, err := io.ReadAll(io.LimitReader(file, schemastore.MaxFileSize+1))
	if err != nil {
		writeError(w, http.StatusBadRequest, "decode", "read body: "+err.Error())
		return
	}
	if int64(len(bodyBytes)) > schemastore.MaxFileSize {
		writeError(w, http.StatusRequestEntityTooLarge, "too_large", schemastore.ErrTooLarge.Error())
		return
	}

	// Compile protobuf-source on ingress; the persisted bytes are
	// always a serialized FileDescriptorSet so the decoder + render
	// endpoints downstream remain identical between the two paths.
	sourceFormat := format
	if format == "protobuf-source" {
		compiled, cerr := protocompile.CompileSingleProto(r.Context(), fileHdr.Filename, bodyBytes)
		if cerr != nil {
			writeInvalidSchemaFile(w, "compile", "The .proto file could not be compiled.", cerr)
			return
		}
		if int64(len(compiled)) > schemastore.MaxFileSize {
			writeError(w, http.StatusRequestEntityTooLarge, "too_large",
				fmt.Sprintf("compiled descriptor set (%d bytes) exceeds %d cap; source was %d bytes",
					len(compiled), schemastore.MaxFileSize, len(bodyBytes)))
			return
		}
		bodyBytes = compiled
		format = "protobuf-fds"
	}

	// Look up the topic + verify it belongs to this vendor.
	t, err := s.reg.GetTopic(r.Context(), id)
	if err != nil {
		if errors.Is(err, registry.ErrNotFound) {
			writeRecoverableError(w, http.StatusNotFound, "notfound", topicNotFoundInOrg, checkTopicKey)
			return
		}
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}
	if t.VendorPrefix != vendor {
		writeRecoverableError(w, http.StatusNotFound, "notfound", topicNotFoundInOrg, checkTopicKey)
		return
	}

	// Write-time format ↔ schema-body consistency check, per schema-doc
	// kind. Mirrors the read-side schema-body check in
	// crates/stethoscope-checks: a topic that declares a schema-bound
	// format must upload a body that actually declares that symbol.
	// Without this gate a vendor can land a permanently-FAIL'ing schema
	// row that only stethoscope surfaces after the fact (the RCA
	// shape). protobuf-source has already been compiled to protobuf-fds
	// above, so only two persisted kinds reach here.
	switch format {
	case "protobuf-fds":
		// "protobuf:<Name>" topics must carry that top-level message.
		if verr := decoder.ValidateFormatAgainstFDS(t.Format, bodyBytes); verr != nil {
			var fme *decoder.FormatFDSMismatchError
			if errors.As(verr, &fme) {
				writeSchemaFormatMismatch(w, "Protobuf message", fme.DeclaredName, fme.FoundNames)
				return
			}
			writeInvalidSchemaFile(w, "fds_decode", "The .fds file could not be read as a Protobuf descriptor.", verr)
			return
		}
	case "xsd":
		// The body must be well-formed XSD regardless of topic format
		// (parity with proto.Unmarshal implicitly gating .fds bodies),
		// and an "xml:<Root>" topic must declare that top-level element.
		if verr := decoder.ValidateXSDWellFormed(bodyBytes); verr != nil {
			writeInvalidSchemaFile(w, "xsd_decode", "The .xsd file is not valid XML Schema.", verr)
			return
		}
		if verr := decoder.ValidateFormatAgainstXSD(t.Format, bodyBytes); verr != nil {
			var xme *decoder.FormatXSDMismatchError
			if errors.As(verr, &xme) {
				writeSchemaFormatMismatch(w, "top-level XML element", xme.DeclaredName, xme.FoundNames)
				return
			}
			writeInvalidSchemaFile(w, "xsd_decode", "The .xsd file is not valid XML Schema.", verr)
			return
		}
	}

	// Pre-check for collision so we don't write the file then fail. The
	// db UNIQUE constraint is still the authoritative dedup gate.
	if existing, err := s.reg.GetSchemaByTopicVersion(r.Context(), id, version); err == nil && existing != nil {
		writeRecoverableError(w, http.StatusConflict, "exists", fmt.Sprintf("This topic already has a schema at version %q.", version), reviewSchemaVersion)
		return
	} else if err != nil && !errors.Is(err, registry.ErrNotFound) {
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}

	// Persist bytes to disk.
	relPath, sha, n, err := s.schemas.Write(id, version, format, bytes.NewReader(bodyBytes))
	if err != nil {
		if errors.Is(err, schemastore.ErrTooLarge) {
			writeError(w, http.StatusRequestEntityTooLarge, "too_large", err.Error())
			return
		}
		writeError(w, http.StatusInternalServerError, "store", err.Error())
		return
	}

	// Identify uploader for audit trail.
	uploadedBy := vendor
	if p := PrincipalFromContext(r.Context()); p != nil && p.Operator {
		uploadedBy = "operator"
	}

	row := &registry.TopicSchema{
		TopicID:       id,
		Version:       version,
		Compatibility: compatibility,
		Format:        format,
		FilePath:      relPath,
		SizeBytes:     n,
		SHA256:        sha,
		UploadedBy:    uploadedBy,
		Content:       bodyBytes,
	}
	if _, err := s.reg.InsertSchema(r.Context(), row); err != nil {
		// Best-effort cleanup of the orphaned file. Subsequent re-upload
		// with the same version will collide on disk too; that's caught
		// by the schemastore Write rename, which surfaces an error the
		// caller resolves by removing the row.
		_ = removeStoreFile(s.schemas, relPath)
		if errors.Is(err, registry.ErrSchemaExists) {
			writeRecoverableError(w, http.StatusConflict, "exists", fmt.Sprintf("This topic already has a schema at version %q.", version), reviewSchemaVersion)
			return
		}
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}

	// Bump topic's schema_ref pointer to the canonical attest/schema/... URI
	// when it's blank — surfaces the published schema in the existing
	// pointer field so the UI's "Schema" column lights up without a UI change.
	if t.SchemaRef == "" {
		t.SchemaRef = "attest/schema/" + t.KeyPattern + "/" + version
		_ = s.reg.UpdateTopic(r.Context(), t)
	}

	detailsJSON, _ := json.Marshal(map[string]any{
		"topic_id":      id,
		"version":       version,
		"format":        format,
		"source_format": sourceFormat,
		"compatibility": compatibility,
		"size_bytes":    n,
		"sha256":        sha,
	})
	_ = s.reg.LogAuditEvent(r.Context(), uploadedBy, "schema-upload", t.KeyPattern, string(detailsJSON))

	writeJSON(w, http.StatusCreated, schemaToEntry(row, schemaFetchURL(t.KeyPattern, version)))
}

// listSchemas returns every schema row for a topic.
// GET /api/vendors/{vendor}/topics/{id}/schemas.
func (s *Server) listSchemas(w http.ResponseWriter, r *http.Request) {
	vendor := r.PathValue("vendor")
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil {
		writeError(w, http.StatusBadRequest, "decode", "id must be integer")
		return
	}
	t, err := s.reg.GetTopic(r.Context(), id)
	if err != nil && !errors.Is(err, registry.ErrNotFound) {
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}
	if err != nil || t.VendorPrefix != vendor {
		writeRecoverableError(w, http.StatusNotFound, "notfound", topicNotFoundInOrg, checkTopicKey)
		return
	}
	rows, err := s.reg.ListSchemasByTopic(r.Context(), id)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}
	out := make([]schemaEntry, 0, len(rows))
	for i := range rows {
		out = append(out, schemaToEntry(&rows[i], schemaFetchURL(t.KeyPattern, rows[i].Version)))
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"topic_id":    id,
		"key_pattern": t.KeyPattern,
		"schemas":     out,
	})
}

// fetchSchemaByKey is the catch-all consumer-facing fetch endpoint:
//
//	GET /api/schemas/<vendor>/<system>/.../<topic-version>?version=v2
//
// Without ?version=, returns the latest uploaded schema. The captured
// path IS the topic's key_pattern; the optional `version` query param
// selects a specific schema version. The first path segment is the
// vendor prefix (per the existing key_pattern convention enforced by
// validateTopic).
//
// Auth: same Bearer-token gate as the rest of /api/. Any authenticated
// principal can fetch any schema — this is a read-only browseability
// endpoint, not a per-vendor confidentiality boundary.
func (s *Server) fetchSchemaByKey(w http.ResponseWriter, r *http.Request) {
	if s.schemas == nil {
		writeError(w, http.StatusServiceUnavailable, "config", "schema store not configured")
		return
	}
	key := r.PathValue("key")
	if key == "" {
		writeError(w, http.StatusBadRequest, "decode", "missing key path")
		return
	}
	// The captured wildcard contains the full key_pattern verbatim. The
	// vendor prefix is the first segment.
	parts := strings.SplitN(key, "/", 2)
	if len(parts) < 2 {
		writeError(w, http.StatusBadRequest, "decode", "key must be <vendor>/<rest...>")
		return
	}
	vendor := parts[0]
	if err := registry.ValidVendorPrefix(vendor); err != nil {
		writeError(w, http.StatusBadRequest, "validate", err.Error())
		return
	}

	t, err := s.reg.GetTopicByVendorKey(r.Context(), vendor, key)
	if err != nil {
		if errors.Is(err, registry.ErrNotFound) {
			writeRecoverableError(w, http.StatusNotFound, "notfound", topicNotFoundInOrg, checkTopicKey)
			return
		}
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}

	var row *registry.TopicSchema
	version := r.URL.Query().Get("version")
	if version == "" {
		row, err = s.reg.GetLatestSchemaForTopic(r.Context(), t.ID)
	} else {
		if verr := registry.ValidSchemaVersion(version); verr != nil {
			writeError(w, http.StatusBadRequest, "validate", verr.Error())
			return
		}
		row, err = s.reg.GetSchemaByTopicVersion(r.Context(), t.ID, version)
	}
	if err != nil {
		if errors.Is(err, registry.ErrNotFound) {
			writeRecoverableError(w, http.StatusNotFound, "notfound", missingSchemaMessage(version), selectSchemaVersion)
			return
		}
		writeError(w, http.StatusInternalServerError, "db", err.Error())
		return
	}

	body, err := row.Body(s.schemas.Open)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "store", err.Error())
		return
	}

	w.Header().Set("Content-Type", contentTypeForFormat(row.Format))
	// A partner-uploaded body is a download, never a document of this origin.
	w.Header().Set("Content-Disposition", attachmentFor(t.KeyPattern, row.Version, row.Format))
	w.Header().Set("X-Schema-Version", row.Version)
	w.Header().Set("X-Schema-Compatibility", row.Compatibility)
	w.Header().Set("X-Schema-SHA256", row.SHA256)
	w.Header().Set("X-Schema-Format", row.Format)
	w.Header().Set("Cache-Control", cacheRevalidate)
	// The stored digest is the validator, so a client that already holds this
	// version gets 304 on If-None-Match (and on If-Modified-Since, from the
	// upload time) instead of the bytes again.
	w.Header().Set("ETag", `"`+row.SHA256+`"`)
	http.ServeContent(w, r, "", time.Unix(row.UploadedAt, 0).UTC(), bytes.NewReader(body))
}

// --- helpers ---------------------------------------------------------

func schemaFetchURL(keyPattern, version string) string {
	return "/api/schemas/" + keyPattern + "?version=" + version
}

func missingSchemaMessage(version string) string {
	if version == "" {
		return "No schema has been uploaded for this topic."
	}
	return fmt.Sprintf("This topic has no schema at version %q.", version)
}

// attachmentFor names the download after the topic key and schema version,
// with every character outside [A-Za-z0-9._-] replaced so a key pattern's
// slashes and wildcards cannot shape the filename.
func attachmentFor(keyPattern, version, format string) string {
	clean := func(s string) string {
		return strings.Map(func(r rune) rune {
			switch {
			case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9', r == '.', r == '_', r == '-':
				return r
			}
			return '_'
		}, s)
	}
	ext := "bin"
	switch format {
	case "protobuf-fds":
		ext = "fds"
	case "xsd":
		ext = "xsd"
	}
	name := clean(keyPattern) + "-" + clean(version) + "." + ext
	return mime.FormatMediaType("attachment", map[string]string{"filename": name})
}

func contentTypeForFormat(format string) string {
	switch format {
	case "protobuf-fds":
		return "application/x-protobuf-descriptor-set"
	default:
		return "application/octet-stream"
	}
}

// removeStoreFile is a best-effort cleanup helper. Soaks the dependency
// on the concrete store type so callers stay simple.
func removeStoreFile(st *schemastore.Store, rel string) error {
	rc, err := st.Open(rel)
	if err != nil {
		return err
	}
	_ = rc.Close()
	// schemastore doesn't expose Remove today — rare orphan case (db
	// insert fails after disk write succeeded) is acceptable as a leak
	// for v1; ops can sweep the dir periodically.
	return nil
}

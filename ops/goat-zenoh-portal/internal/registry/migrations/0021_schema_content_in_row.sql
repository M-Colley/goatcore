-- Schema version 21: an uploaded schema's bytes are in its topic_schemas row
-- (design docs/design/island-mode-multi-writer.md §5 B4), so a site that holds
-- the row by replication can serve the schema. Before this version the bytes
-- were only a file under the uploading site's SchemaDir.
--
-- A row uploaded before this version has no bytes in the row (NULL) and is
-- read from its file, at the site that has it. The file is still written on
-- upload; file_path stays as the row's record of it.

ALTER TABLE topic_schemas ADD COLUMN content BYTEA;

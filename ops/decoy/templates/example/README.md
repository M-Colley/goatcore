# Example decoy templates

These templates show the format. They are served only by the synthetic goatnet and by tests.
A goatnet supplies its own templates in its overlay: answers built from these public files
would be recognizable.

| File | Used for |
|---|---|
| `http-*.tmpl` | The responder's answer to a request |
| `zenoh-*.tmpl` | The responder's answer to a Zenoh query under the decoy prefix; without one, an `http` template is used |
| `forbidden-*.tmpl` | The responder's answer when a decoy credential is presented |
| `doc-<name>.tmpl` | A planted false-documentation file (`template: <name>` in the declaration) |
| `cred-<name>.tmpl` | A planted decoy-credential file |
| `bait-<bait>-<name>.tmpl` | A planted bait file: `bait` is `passwords`, `dotenv` or `db-dump`. A drawn entry point picks one of the files for its bait |
| `words.txt` | Host words, one DNS label per line |

An `http`, `zenoh` or `forbidden` template may begin with `#! status=<code> type=<media type>`; a Zenoh reply
uses the media type as its encoding and has no status.

Fields: `{{host1}}` `{{host2}}` `{{host3}}` (decoy host names), `{{path1}}` `{{path2}}` `{{path3}}`,
`{{token}}` (a decoy credential), `{{user}}`, `{{role}}`, `{{self}}` (the host that was asked, or the key a Zenoh reply carries),
`{{key1}}` `{{key2}}` `{{key3}}` (further keys under the decoy Zenoh prefix; Zenoh replies only),
`{{zone}}`, `{{stop_notice}}`.

A `cred-<name>.tmpl` for a provider-issued credential (`credential: netbird-setup-key`) also has
`{{setup_key}}`, the issued value read at plant time from the entry's `value_env`, and
`{{management_url}}`, the entry's `management_url`.

Bait templates also have `{{password}}` `{{password2}}` `{{password3}}` (decoy passwords the listeners
recognize; `{{password_url}}` `{{password2_url}}` `{{password3_url}}` are the same values percent-encoded for a URL), `{{db_user}}`, `{{db_name}}`, `{{ssh_user}}`, `{{ssh_port}}` and `{{pg_port}}` (the ports the
decoy listeners drew this period) and `{{date}}`.

`[[a|b|c]]` anywhere in a template is a choice: each placement draws one alternative, so two hosts
carry differently worded files.

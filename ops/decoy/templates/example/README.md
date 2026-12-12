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

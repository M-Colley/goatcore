# Connect to the Zenoh fabric

Use this guide with the credential bundle issued during enrollment. The portal
contains topic declarations and schemas. The Zenoh router carries the data.

## Connection details

| Item | Value |
|---|---|
| Portal base URL | `<portal-url>` |
| Zenoh router endpoint | `<router-endpoint>` |
| Assigned prefix | `<vendor>` |
| Fabric CA file in this bundle | `<ca-root-cert-name>` |
| Certificate URI-SAN prefix | `<uri-san-prefix>` |

Keep the private key and the portal API key private. Use the certificate and CA
file from the bundle when connecting to Zenoh. Use the portal key delivered
during enrollment for authenticated portal requests. Ask the operator to reissue
an expired bundle link or replace a missing key.

## Discover topics and request access

Sign in to the portal and choose **Catalog → Browse everything**. A registration
lists the topic key, description, format, and schema versions. Open **Schema
lookup** to inspect the fields and download a versioned schema.

Use **Inspector** for live samples available through the portal. Direct
subscriptions use your enrolled fabric credential and the router's read
permissions. To consume sealed data, use **Data Access** to request access from
the producer. The recipient needs the key for the sealed payload. Catalog
entries and access labels describe the data and its intended audience.

## Run the publisher and subscriber

Set `PORTAL` to the portal base URL in **Connection details**. Run these commands
from the unpacked bundle directory:

```bash
: "${PORTAL:?Set the portal base URL}"
ZENOH_VERSION=$(curl --fail --silent --show-error "$PORTAL/api/fabric/config" | jq -er '.zenoh.version')
python3 -m venv .venv
. .venv/bin/activate
python -m pip install "eclipse-zenoh==$ZENOH_VERSION" protobuf
```

Run `python first-subscriber.py` in one terminal and `python first-publisher.py`
in another, with the environment active in each. The scripts use the configured
router endpoint and the certificate files from your bundle. Receiving your own
sample verifies the connection and your permissions for that key.

If you connect another client, use the configured endpoint hostname, enable
mutual TLS, and verify the peer name. For router peering, open **Peering →
Peering Guide** and generate the router config with **Peering → Router Config**.

## Declare a topic and schema

1. Open **Catalog → Register a topic**, or use
   `POST /api/orgs/{org}/topics` with your scoped portal key.
2. Register the exact key your publisher uses under your assigned prefix, such
   as `<vendor>/sensors/temperature/v1`. Set the format to match the payload.
3. Use **Upload schema** on the topic row or
   `POST /api/orgs/{org}/topics/{id}/schemas`. Choose a single-file `.proto`
   or a precompiled `.fds` for Protobuf, or an `.xsd` for schema-bound XML.
4. Open **Schema lookup** with the registered key and confirm the schema
   version and fields.

Use a new topic key for a breaking payload change. Upload a new schema version
to retain earlier artifacts when the topic key stays the same. The Peering
Guide has runnable registration and schema-upload examples. The
`/api/vendors` routes remain available as deprecated compatibility aliases.

## Get help

Use **Peering → Our Config** to confirm the endpoint and trust anchor and
**Peering → Connectivity Probe** to diagnose reachability. Share the affected
topic key, format, and error message when asking for help.

Feedback channel: <feedback-channel>

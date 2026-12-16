// Package config holds the runtime configuration for goat-zenoh-portal.
//
// Loaded from CLI flags (primary) and env vars (override for container
// deployment per ADR 0207 Quadlet pattern). No config file; the portal is
// configuration-light enough that adding YAML/TOML buys nothing.
package config

import (
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

// DefaultMaxStreamsPerPrincipal is the per-key live-stream cap when
// PORTAL_MAX_STREAMS_PER_PRINCIPAL is unset: room for a person with several
// inspector tabs, not for a fan-out of polls against the router.
const DefaultMaxStreamsPerPrincipal = 8

// DefaultBundleTTL is how long a bundle download link works after it is
// minted when PORTAL_BUNDLE_TTL is unset. The tarball holds the org's private
// key, and the link is its only credential.
const DefaultBundleTTL = 24 * time.Hour

// Identity-model values for Config.IdentityModel.
const (
	// IdentityModelPerVendor is the legacy trial-fabric model: one cert per
	// vendor (CN=<vendor>-trial-peer), per-vendor write rules rendered into
	// the live ACL and SIGHUP'd in. The default.
	IdentityModelPerVendor = "per-vendor"
	// IdentityModelPerUUID is the slot-pool model (ADR 1025): the router
	// pre-bakes N numbered slots; onboarding allocates a free slot and mints a
	// cert whose CN *is* the slot anchor. No per-onboard ACL edit, no restart.
	IdentityModelPerUUID = "per-uuid-slot-pool"
)

// Config holds everything the portal needs to run.
type Config struct {
	// HTTP listener.
	Listen string

	// IdentityModel selects how onboarding mints identity + grants writes:
	// "per-vendor" (ACL-render per vendor) or "per-uuid-slot-pool"
	// (allocate a pre-baked slot, mint CN=<slot-anchor>, no ACL edit).
	// ADR 1025. Default per-vendor.
	IdentityModel string

	// SlotPoolSalt + SlotPoolSize configure the per-uuid slot pool. Used only
	// when IdentityModel == per-uuid-slot-pool. The salt is per-goatnet (must
	// match the router template's zenoh_slot_pool_salt byte-for-byte so the
	// portal's anchors equal the router's pre-baked rules) and distinct across
	// goatnets. Size must be ≥ the router's zenoh_slot_pool_size.
	SlotPoolSalt string
	SlotPoolSize int
	// MaxStreamsPerPrincipal caps how many /api/topics/stream connections one
	// vendor or slot key may hold open at once. Each stream polls the router's
	// REST plugin every second, and the stream router carries no proxy rate
	// limiter, so without it any key could open N streams for N polls a
	// second. Operators are exempt. 0 disables the cap.
	MaxStreamsPerPrincipal int

	// Peer probation policy (ADR 1232 stages 4 and 5). Zero takes the
	// registry default: close period 10 minutes, cure window 7 days, reminder
	// interval 48 hours.
	PeerProbationClosePeriod      time.Duration
	PeerProbationCureWindow       time.Duration
	PeerProbationReminderInterval time.Duration
	// BundleTTL is how long a bundle download link works after it is minted.
	// After it the link answers 410 and the bundle is re-issued by a rotate.
	// Must be positive.
	BundleTTL time.Duration

	// LazySlotStorage (per-uuid-slot-pool only): when true, the router does NOT
	// pre-cut a rocksdb store per pool slot (zenoh_lazy_slot_storage), so the
	// portal live-adds a slot's <anchor>/** store via the admin REST API at mint
	// (AddStorage, best-effort). When false the store is pre-cut and no
	// live add is needed. See zenoh-storage-taxonomy-sharding.md.
	LazySlotStorage bool

	// TopicBudgetSelfBlock is the automatic self-service distinct-stored-key
	// allowance every onboarded slot holds (cardinality allocation §2 tier 1;
	// must equal the goatnet's zenoh_topic_budget_self_block). 0 = unset —
	// the /api/budget-projection endpoint then refuses (503) so the crawler
	// degrades to its honest stale/unavailable states instead of silently
	// reclassifying every auto-block owner as unmeasured.
	TopicBudgetSelfBlock int

	// DBDSN is the Postgres database holding the registry (env PORTAL_DB_DSN,
	// flag --db-dsn; required). Pending schema migrations run at startup.
	DBDSN string
	// DBPath is the SQLite file the registry lived in before ADR 1165 step A
	// (env PORTAL_DB, flag --db). The server no longer opens it; it is read only
	// so that a deploy which still passes it without a DSN is refused with the
	// import instruction instead of a bare "missing DSN". cmd/store-migrate is
	// what reads the file.
	DBPath string

	// SlotRanges is each site's share of the slot pool (env
	// PORTAL_SLOT_RANGES, flag --slot-ranges): comma-separated site:lo-hi, the
	// same list at every site of the goatnet. The hub writes it; a portal at
	// any other site writes none and refuses to start unless the list is the
	// one the hub wrote (design island-mode-multi-writer.md §5.2). With
	// GOAT_SITE set, a portal claims slots only inside its own ranges. Empty
	// declares none, and is refused with GOAT_SITE set.
	SlotRanges string

	// RosterPath is the committed declared-half registry artifact
	// docs/operators/roster.json (generated by ops/operators/gen-roster.py),
	// bind-mounted into the container by the role. The Data-Access COP reads it
	// to reconcile declared (roster) vs actual (live) identity state — without
	// it, identities reconcile to StateUnknown (can't tell cut-off from
	// never-onboarded). Empty = disabled (the COP degrades to that gap).
	// Identity-grammar Phase B (ADR 1031 / ADR 1043).
	RosterPath string

	// ReleaseSetsPath is the committed release-set registry
	// ops/permissions/release-sets.yaml (ADR 1027, data-access program B2),
	// bind-mounted by the role. The Data-Access COP reads it to reveal which
	// partner orgs may receive which release lanes (the governance picture);
	// the B2.1 ACL carve reads the same file to cut static `release/<set>/**`
	// read lanes. Empty = disabled (the COP notes release-set membership is
	// not declared). Reads stay flat until the B2.1 partition enforces.
	ReleaseSetsPath string

	// PartnerSlotBlocksPath is the rendered partner-slot-block declaration
	// (ADR 1138) — the PORTAL half of the pre-cut partner ranges. The router
	// reads `zenoh_partner_slot_blocks` from group_vars; the goat-zenoh-portal
	// role renders that SAME variable to this file so both halves agree. If
	// they disagree the portal hands a partner a slot the router does not treat
	// as one, and that partner reads the whole fabric silently.
	//
	// Empty = the goatnet declares no blocks; a mint requesting partner_lanes
	// is then REFUSED rather than falling back to an ordinary slot.
	PartnerSlotBlocksPath string

	// CoalitionFrameworksPath is ops/identity/coalition-frameworks.yaml (ADR
	// 1077). With RosterPath it lets the COP DERIVE the member release lane
	// (REL-COALITION) from onboarded orgs' nations (B2.2) — a coalition MEMBER
	// auto-lands in the framework's member lane without a hand edit. Empty
	// disables the derivation. CoalitionFramework is the goatnet's ACTIVE
	// framework; empty ⇒ the registry default_framework.
	CoalitionFrameworksPath string
	CoalitionFramework      string

	// Zenoh REST plugin endpoint. Portal proxies GET requests for "last value"
	// reads through this. When ZenohRestFake is true, the proxy returns canned
	// responses for testing without a router up.
	ZenohRest     string
	ZenohRestFake bool

	// ACLConfigPath is the live zenohd config.json5 the router reads.
	// The portal applies marker-based incremental edits (per-vendor
	// rule + subject + policy + storage) and SIGHUPs the router so the
	// access_control + storage_manager modules reload. Flag --acl-config
	// (was --acl-output). Typically /etc/goat-zenoh/config.json5.
	ACLConfigPath string

	// ACLContainerName is the docker container running zenohd. The
	// portal sends SIGHUP via the Docker Engine API over a mounted
	// socket. Typically goat-zenoh-router.
	ACLContainerName string

	// ACLDockerSocket is the docker engine socket used to SIGHUP the router
	// after an ACL edit. Empty (the default) sends no signal: zenohd 1.9
	// ignores SIGHUP, the edit applies through admin-REST or the next router
	// restart, and a mesh-facing service holding the host's Docker socket is
	// root on the host (GHSA-6828).
	ACLDockerSocket string

	// ACLStorageDirPrefix is the rocksdb parent dir the per-vendor
	// storage stanza references. Each vendor's storage spawns at
	// <ACLStorageDirPrefix>/<vendor>. Typically
	// /var/lib/goat-zenoh/rocksdb.
	ACLStorageDirPrefix string

	// ACLReloadFake skips the SIGHUP step (the marker edit still
	// runs). Used in dev / lab spike where there's no live router.
	ACLReloadFake bool

	// ACLAdminRESTURL is the Zenoh router's admin-REST base URL (e.g.
	// "http://goat-zenoh-router:8000"). When set AND the router
	// has `adminspace.permissions.write: true`, the portal's vendor-
	// mint flow live-adds the per-vendor storage stanza via admin-
	// space PUT instead of relying on SIGHUP. When empty
	// or the router rejects the write, the mint still succeeds (on-
	// disk write is in place) but the change requires a planned
	// router restart to take effect on the live router. Best-effort.
	ACLAdminRESTURL string

	// LeafValidity is cert-sign --validity for every vendor and slot client
	// leaf the portal mints; 0 = certmint's default, 8760h. A leaf is renewed
	// by an operator rotation; GET /api/slots/lifecycle lists each assigned
	// slot's current leaf expiry.
	LeafValidity time.Duration

	// cert-sign shell-out for vendor mint.
	CertSignBin            string // path to cert-sign binary; "" means look up in $PATH
	BundleCreateBin        string // path to bundle-create binary; mints the goat-cli .cbor into the tarball; "" omits the .cbor
	CertSignFake           bool   // when true: produce stub cert/key/tarball (test mode)
	CABundleDir            string // dir holding root-cert.pem + ca.key.age for the CA
	AgeIdentityPath        string // operator's age identity file (decrypts the CA key)
	CertSignCAID           string // --ca-id value for cert-sign invocation
	CertSignSiteID         string // --site-id value (the CA site id)
	CertSignOrg            string // --org value: the Subject O of minted leaves. "" omits the flag, so cert-sign uses its built-in default.
	CertSignURIPrefix      string // URI-SAN prefix; per-goatnet Set per env via the role; the built-in default is an example value.
	CertSignCNSuffix       string // per-vendor-mode leaf CN suffix (legacy "-trial-peer"). Per-uuid-slot-pool mode overrides CN to the bare slot anchor, so this is unused there; kept configurable so a non-slot goatnet can drop the "trial" wording.
	CertSignDNSSuffix      string // DNS-SAN suffix; SAN is "client.<principal>.<suffix>" (per-goatnet). In the cert; not ACL-load-bearing.
	CARootCert             string // path to the CA root cert PEM (bundled into onboarding tarballs)
	BundleCAPubkey         string // path to the PUBLIC key of the CA that signs the .cbor; shipped in the tarball so `goat ca add` works. "" omits it.
	OnboardingPacket       string // path to the onboarding markdown bundled into the tarball
	OnboardingPacketName   string // in-tarball filename for the onboarding packet (legacy "zenoh-trial-onboarding.md"); per-goatnet
	OnboardingTarballStem  string // filename stem for the minted onboarding tarball (per-goatnet)
	OnboardingRootCertName string // in-tarball filename for the CA root cert (per-goatnet)
	VendorBundleDir        string // directory where minted onboarding tarballs are dropped

	// RecipientKeysDir is the by-anchor PUBLIC recipient-cert store (U7
	// publish-my-key distribution): every mint/rotation drops the public leaf
	// at <dir>/<anchor>.pem; GET /api/access/recipient-cert serves it and
	// grant-keyd syncs it into its cert_dir. Public certs only — never keys.
	// Empty disables both the persist and the endpoint.
	RecipientKeysDir string

	// SchemaDir is the v1 portal-local store for uploaded schema bodies
	// (Block 85). Files land at <SchemaDir>/<topic_id>/<version>.<ext>.
	// Long-term: replaced by Zenoh fabric storage at attest/schema/...
	// per the design memo at docs/design/portal-schema-publishing.md.
	SchemaDir string

	// Operator API key (super-user). Vendor API keys are minted at vendor
	// registration and live (hashed) in the registry.
	//
	// Legacy single-key form: a match resolves to the default operator
	// handle "operator". Kept working for backward compatibility; new
	// deployments should prefer the per-person OperatorAPIKeys map so the
	// audit trail attributes each action to a named person.
	OperatorAPIKey string

	// OperatorAPIKeys maps a per-person operator handle to that person's
	// Bearer token. Parsed from
	// PORTAL_OPERATOR_API_KEYS in the form
	// "handle1:key1,handle2:key2" (comma-separated handle:key pairs).
	// resolvePrincipal sets Principal.Actor to the matched handle so
	// LogAuditEvent + the access log attribute the action to the person.
	// May be combined with the legacy single OperatorAPIKey (merged; the
	// single key registers under the default handle "operator").
	OperatorAPIKeys map[string]string

	// OperatorAPIKeysDir is an on-host directory holding SERVICE operator
	// keys as `handle:key` lines (one or more per file, `#` comments + blanks
	// ignored), merged INTO OperatorAPIKeys with the env set winning on a
	// handle conflict. It decouples credentials from the per-laptop deploy env:
	// a key written here lives on a persistent host volume, so a portal
	// redeploy from any operator laptop cannot drop it (unlike
	// PORTAL_OPERATOR_API_KEYS, which is re-rendered from the deploying
	// laptop's direnv). Absent/empty dir = no-op.
	//
	// This used to say "never put HUMAN per-person keys here — those stay
	// env-managed so they remain removable". That reasoning was sound while the
	// directory was read only at startup: a file dropped on a host with no way
	// to notice its removal is a credential nobody can retire. It no longer
	// holds. OperatorKeys re-reads this directory while the portal runs, so
	// removing a file IS revocation and takes effect within one interval —
	// which makes the directory the right home for human keys too, and makes
	// issuing one a console action rather than an envrc edit plus a redeploy.
	OperatorAPIKeysDir string

	// OperatorKeys is the LIVE view the request path consults: the env keys
	// above, merged with the directory, re-read on an interval. Issuing or
	// revoking an operator key is an ordinary operation against the directory
	// rather than an envrc edit plus a redeploy — see operator_key_store.go for
	// which tier is frozen and which is live, and why a read failure keeps the
	// last good set while a successful smaller read is honoured as revocation.
	OperatorKeys *OperatorKeyStore

	// OperatorAPIKeysReloadInterval is how often the directory tier is
	// re-read. It is a duration string so "0" can mean the pre-reload
	// behaviour exactly, for a goatnet that wants keys frozen at boot.
	OperatorAPIKeysReloadInterval string

	// OperatorAPIKeysRevokedLedger is where the portal keeps every operator-key
	// revocation it has read from a tombstone (GHSA-2w7v), so a missing or
	// emptied key directory never re-accepts a revoked env key. Empty = a
	// dotfile beside the key directory (DefaultRevocationLedgerPath). It must
	// be persistent and outside the key directory. The role keeps it on the
	// same data bind mount as the key directory, so wiping that whole data
	// directory loses both; the console's offboard check then reports the
	// handle not verifiably revoked and reconcile --apply rewrites the
	// tombstone. Handles match case-sensitively here; the console folds case.
	OperatorAPIKeysRevokedLedger string

	// Whether vendor registration is operator-approved (one-step) vs
	// auto-approved. Per the design's open decision: start operator-approved.
	OperatorApprovalRequired bool

	// Per-actor throughput-envelope declare step (ADR 1045 /
	// docs/design/qos-throughput-envelopes.md). EnvelopeDefaultClass is the
	// QoS class whose rough baseline seeds a new actor's default envelope at
	// registration (the portal doesn't observe an actor's class at onboard
	// time; C2 situational is the common default). EnvelopeBaselinesJSON
	// optionally overrides the built-in per-class baseline table without a
	// rebuild — a JSON object {"C2":{"min_msgs_per_s":…,…},…}; empty uses the
	// built-in rough placeholders (registry.DefaultBaselines). Envelopes are
	// advisory governance metadata; they never gate registration.
	EnvelopeDefaultClass  string
	EnvelopeBaselinesJSON string

	// PrometheusURL is where the swimlane's distinct-topic counts come from
	// The audit-subscriber already exports goat_audit_samples_total
	// labelled by DECLARED key pattern, so this reads a bounded series count
	// instead of the portal materialising unbounded registry rows to derive the
	// same number.
	//
	// Empty is a valid, ordinary configuration: the swimlane then renders the
	// count as unavailable rather than as zero. It is NOT a fallback to a
	// local default — a wrong Prometheus is worse than none, because it would
	// put another goatnet's numbers on this one's screen.
	PrometheusURL string

	// Trusted-proxy header for Traefik front-deployment. When set, the API
	// reads the client identity from this header instead of the connection
	// peer address. Empty disables.
	ForwardedIdentityHeader string

	// Sunset date displayed in the onboarding banner (informational only).
	SunsetDate string

	// Vendor-facing tarball-render parameters. Used at vendor-mint time to
	// substitute the documented placeholders in the in-tarball onboarding
	// markdown and to bake the right endpoint into the worked
	// first-publisher.py example. Closes F-DOG-5 (verbatim onboarding doc)
	// and F-DOG-10/11/14 (vendor has to discover the mTLS posture).
	RouterEndpoint  string // e.g. "tls/zenoh.goat.example:7447"
	PortalPublicURL string // e.g. "https://portal.goat.example"
	// OnboardPublicURL is the OPTIONAL onboarding-engine URL (goat-id-console),
	// e.g. "https://onboard.site.netbird.example.net". Baked into minted
	// goat-cli bundles as onboard_endpoint (docs/design/onboarding-extraction-plan.md);
	// empty on goatnets without the onboard route (CLI portal-falls-back).
	OnboardPublicURL string
	FeedbackChannel  string // e.g. "Matrix #goat-trial-feedback"
	// FabricName is the fabric_name /api/fabric/config reports.
	FabricName string

	// IntakeBaseURL is the PUBLIC front-desk base a candidate-onboarding
	// one-time link is built against (ADR 1062), e.g.
	// "https://intake.goat.example". This is the thin stateless public
	// collector (step 2), distinct from PortalPublicURL (the mesh-only portal).
	// When empty, POST /api/onboard/invite returns the token + a relative
	// intake_path only — it never fabricates an absolute URL.
	IntakeBaseURL string

	// NotifyConsoleURL + NotifyToken wire the candidate stage-notification
	// channel (onboarding-notifications.md increment 3): on each onboarding
	// transition the portal fires a best-effort POST to the id-console's
	// /api/notify (e.g. "http://goat-id-console:8080"), which owns the email
	// (SES) send. Both empty by default — the feature is off and every
	// transition behaves exactly as before. Fire-and-forget: a notify failure
	// never blocks or fails the transition.
	NotifyConsoleURL string
	NotifyToken      string

	// ConsoleLookupToken gates the read-only sponsorship-by-email lookup the
	// id-admin-console calls for sponsor-scoped onboarding (ADR 1072). Empty
	// falls back to NotifyToken (the same console↔portal trust pair); with
	// BOTH empty the lookup admits only operator bearers.
	ConsoleLookupToken string

	// KratosAdminURL is the site-Kratos admin endpoint the portal queries
	// to render the per-vendor identity roster on /admin/vendor-activity.html.
	// Optional: when empty, the admin page renders activity counts without
	// the associated-identities column (and notes the gap inline). On a trial site
	// the admin port is mesh-only (Kratos admin has no auth — network
	// segmentation is the gate; portal lives on the same docker network).
	KratosAdminURL string

	// Vendor-progress swimlane (Block 88; docs/design/portal-vendor-progress.md).
	// All four flags graceful-no-op when empty so a partial deploy still
	// renders the progress page with "—" cells for the missing column.
	NetbirdMgmtURL      string // netbird-mgmt base URL for L2 peer polling
	NetbirdAPIToken     string // PAT for the mgmt URL
	NetbirdPollInterval string // e.g. "60s"

	// Machine-enrollment mesh leg (ADR 1116 §9). MeshSitePrefix is the goatnet's
	// NetBird group-name prefix — the same one netbird_acl_taxonomy.yml declares
	// — so a node-class can be resolved to a real group. MeshKeyMintEnabled turns
	// the write on; it reuses NetbirdMgmtURL + NetbirdAPIToken, which are
	// read-only today. Default OFF because a portal without those credentials
	// cannot mint, and a leg that silently no-ops would leave the operator
	// believing the class picked the groups when a human still did.
	MeshSitePrefix     string
	MeshKeyMintEnabled bool
	MeshKeyTTL         string // e.g. "24h" — the window to join, not the peer's life
	// NetbirdLedgerDSN is a Postgres DSN for NetBird's database, as a role whose
	// only rights there are EXECUTE on goat_revoke_netbird_machine and
	// goat_netbird_machine_revoked (revocation-guard/netbird.sql). Set, a machine
	// revoke records the machine in NetBird's revocation ledger (rule X5) and a
	// machine mint refuses a machine revoked there. Empty: neither happens, and
	// the revoke response says netbird_subject: not_configured.
	NetbirdLedgerDSN string
	// MeshExercisePrefixes maps exercise names to their EX-* group prefixes
	// ("drill1=EX-DRILL1,drill2=EX-DRILL2"). Rendered by ansible from the
	// taxonomy's netbird_exercises — one fact, one home; the portal never
	// invents an exercise. Empty = no exercise-scoped minting on this goatnet.
	MeshExercisePrefixes string
	AuditS3CABundle      string
	AuditS3Endpoint      string // MinIO endpoint for L3/L4 audit tail
	AuditS3Bucket        string // default "audit-integrity"
	AuditS3Region        string // default "us-east-1"
	AuditS3AccessKey     string
	AuditS3SecretKey     string
	AuditSubscriberID    string // default "site-A"; the role sets it per goatnet
	AuditTailInterval    string // e.g. "30s"
	// Replay shares the site endpoint, but never audit bucket credentials.
	ReplayS3Bucket    string
	ReplayS3AccessKey string
	ReplayS3SecretKey string

	// Block 94 cross-surface deep-link contract — sibling-surface
	// base URLs. Surfaced verbatim at GET /api/siblings; the static
	// catalog JS reads them on page load to render `diagnose ↗` +
	// `tail ↗` buttons on vendor / topic / progress rows. Empty =
	// no sibling at this deployment = no button (URL-only contract,
	// no runtime coupling). See docs/design/zenoh-surface-deep-links.md.
	SiblingPanoscopeURL   string
	SiblingStethoscopeURL string
	SiblingFlashlightURL  string

	// DataLabelAccessDefault is the per-goatnet access lane an UNLABELED
	// producer inherits (ADR 1075 §2 / data_labels.access.default). Sandbox
	// goatnets = "community" (the ratified full-access default);
	// operational goatnets set "org" or "controlled". Empty resolves to
	// community — the fail-safe-open sandbox posture, never a silent
	// restriction. The value is a closed-enum access lane; the portal validates
	// it at startup. Generalized per goatnet via PORTAL_DATA_LABEL_ACCESS_DEFAULT.
	DataLabelAccessDefault string

	// GovernBootstrapOpen sets the per-goatnet DEFAULT for org data-governance
	// authority (ADR 1102). When true (the kick-start posture), any member of an
	// org that has NOT yet nominated a governance admin may govern it — the
	// goatnet starts open and orgs narrow themselves to named admins as they
	// mature. When false (the canonical fail-closed posture), only nominated
	// admins govern; a new org is seeded with its first member so it is never
	// born locked out. Either way, an org WITH active nominations is governed
	// ONLY by its nominees — narrowing is unconditional. Default true so every
	// current goatnet keeps today's behavior until an operator deliberately
	// closes it. Per-goatnet via PORTAL_GOVERN_BOOTSTRAP_OPEN.
	GovernBootstrapOpen bool

	// GovernReconcileInterval is how often the ADR 1102 governance cutover
	// re-checks for a new zero-admin org to first-member-seed (fail-closed only;
	// no-op under bootstrap-open). The one-time all-members migration is
	// marker-guarded and runs once regardless. Default "5m". Per-goatnet via
	// PORTAL_GOVERN_RECONCILE_INTERVAL.
	GovernReconcileInterval string

	// Pod carriage (ADR 1251, docs/design/pod-carriage-and-provenance.md).
	// CarriageMaxRuleDays is the longest a named or temporary carriage rule
	// (and a pod's local rule) may run; 0 = the default, 90.
	// CarriageReactivationDays is how long after archiving a rule's owner may
	// reactivate it in one step; 0 = the default, 183 (six months).
	// CarriageRead is the comma-separated read set every pod generation
	// carries for its sources; "" = "*/**". A bare "**" is refused (ADR 1123).
	// CarriageSignerKey / CarriageSignerCert are PEM files: the ECDSA P-256 key
	// that signs pod rule generations and the certificate pods verify them
	// with. Unset = the generation route answers 503 config.
	CarriageMaxRuleDays      int
	CarriageReactivationDays int
	CarriageRead             string
	CarriageSignerKey        string
	CarriageSignerCert       string

	// Lexicon drives the display-only vocabulary of the web UI (product
	// name/title, the top-level-entity noun, the panoscope nav link). Machine
	// paths, API routes, cert URI-SANs, and the registry stay vendor-keyed +
	// UUID-anchored — this is serve-time substitution only. Defaults reproduce
	// the legacy "Zenoh Trial — Vendor Portal" wording; a goatnet overrides via
	// PORTAL_LEX_*. See docs/design/portal-lexicon.md.
	Lexicon Lexicon
}

// LoadFromFlags parses the standard `serve` subcommand flags and applies env
// var overrides where provided. Required-field validation lives in Validate.
func LoadFromFlags(args []string) (*Config, error) {
	fs := flag.NewFlagSet("serve", flag.ContinueOnError)
	cfg := &Config{}
	var envErrs []error

	fs.StringVar(&cfg.Listen, "listen", envOr("PORTAL_LISTEN", "127.0.0.1:8090"), "HTTP listener address")
	fs.StringVar(&cfg.IdentityModel, "identity-model", envOr("PORTAL_IDENTITY_MODEL", IdentityModelPerVendor), "Onboarding identity model: per-vendor or per-uuid-slot-pool (ADR 1025)")
	fs.StringVar(&cfg.SlotPoolSalt, "slot-pool-salt", envOr("PORTAL_SLOT_POOL_SALT", ""), "Per-goatnet salt for the per-uuid slot pool; MUST match the router template's zenoh_slot_pool_salt (per-uuid mode only)")
	fs.IntVar(&cfg.MaxStreamsPerPrincipal, "max-streams-per-principal", envInt("PORTAL_MAX_STREAMS_PER_PRINCIPAL", DefaultMaxStreamsPerPrincipal), "Concurrent /api/topics/stream connections one vendor or slot key may hold (operators exempt); 0 disables the cap")
	fs.DurationVar(&cfg.BundleTTL, "bundle-ttl", envDuration("PORTAL_BUNDLE_TTL", DefaultBundleTTL), "How long a bundle download link works after it is minted (the tarball holds the private key)")
	fs.IntVar(&cfg.SlotPoolSize, "slot-pool-size", envInt("PORTAL_SLOT_POOL_SIZE", 0), "Number of slots to bake into the registry; MUST equal the router's zenoh_slot_pool_size (per-uuid mode only)")
	fs.BoolVar(&cfg.LazySlotStorage, "lazy-slot-storage", envBool("PORTAL_LAZY_SLOT_STORAGE", false), "Per-uuid mode: the router does not pre-cut a store per pool slot; live-add the slot's <anchor>/** store via admin-REST at mint (must match the router's zenoh_lazy_slot_storage)")
	fs.IntVar(&cfg.TopicBudgetSelfBlock, "topic-budget-self-block", envInt("PORTAL_TOPIC_BUDGET_SELF_BLOCK", 0), "Automatic self-service topic-budget allowance every onboarded slot holds (must equal zenoh_topic_budget_self_block); 0 disables the budget-projection endpoint")
	fs.StringVar(&cfg.DBDSN, "db-dsn", envOr("PORTAL_DB_DSN", ""), "Postgres DSN of the registry database (required)")
	fs.StringVar(&cfg.SlotRanges, "slot-ranges", envOr("PORTAL_SLOT_RANGES", ""), "Each site's share of the slot pool, site:lo-hi[,site:lo-hi...], the same at every site; written at the hub only; empty declares none")
	fs.StringVar(&cfg.DBPath, "db", envOr("PORTAL_DB", ""), "SQLite registry path of the pre-Postgres build; not opened, only refused with the import instruction")
	fs.StringVar(&cfg.RosterPath, "roster-path", envOr("PORTAL_ROSTER_PATH", ""), "Path to the committed declared-half registry docs/operators/roster.json (Data-Access COP reconciliation); empty disables")
	fs.StringVar(&cfg.ReleaseSetsPath, "release-sets-path", envOr("PORTAL_RELEASE_SETS_PATH", ""), "Path to the committed release-set registry ops/permissions/release-sets.yaml (ADR 1027 B2 governance reveal); empty disables")
	fs.StringVar(&cfg.PartnerSlotBlocksPath, "partner-slot-blocks-path", envOr("PORTAL_PARTNER_SLOT_BLOCKS_PATH", ""), "Path to the rendered partner-slot-block declaration (ADR 1138); must mirror zenoh_partner_slot_blocks. Empty = no blocks, and a partner_lanes mint is refused rather than issued an ordinary slot")
	fs.StringVar(&cfg.CoalitionFrameworksPath, "coalition-frameworks-path", envOr("PORTAL_COALITION_FRAMEWORKS_PATH", ""), "Path to ops/identity/coalition-frameworks.yaml (ADR 1077); with roster-path, derives the member release lane from onboarded orgs' nations (B2.2); empty disables")
	fs.StringVar(&cfg.CoalitionFramework, "coalition-framework", envOr("PORTAL_COALITION_FRAMEWORK", ""), "This goatnet's active coalition framework (e.g. nato); empty uses the registry default_framework")
	fs.StringVar(&cfg.ZenohRest, "zenoh-rest", envOr("PORTAL_ZENOH_REST", "http://127.0.0.1:8000"), "Zenoh REST plugin URL")
	fs.BoolVar(&cfg.ZenohRestFake, "zenoh-rest-fake", envBool("PORTAL_ZENOH_REST_FAKE", false), "Use fake Zenoh REST responses (dev/test)")
	fs.StringVar(&cfg.ACLConfigPath, "acl-config", envOr("PORTAL_ACL_CONFIG", "/etc/goat-zenoh/config.json5"), "Live zenohd config.json5 the portal edits between BEGIN/END markers and SIGHUPs")
	fs.StringVar(&cfg.ACLContainerName, "acl-container-name", envOr("PORTAL_ACL_CONTAINER_NAME", "goat-zenoh-router"), "Docker container running zenohd; receives SIGHUP after each ACL edit")
	fs.StringVar(&cfg.ACLDockerSocket, "acl-docker-socket", envOr("PORTAL_ACL_DOCKER_SOCKET", ""), "Docker engine socket used only to SIGHUP the router after an ACL edit; empty (the default) sends no signal and needs no socket. zenohd 1.9 ignores SIGHUP; changes apply through admin-REST or the next router restart")
	fs.StringVar(&cfg.ACLStorageDirPrefix, "acl-storage-dir-prefix", envOr("PORTAL_ACL_STORAGE_DIR_PREFIX", "/var/lib/goat-zenoh/rocksdb"), "Rocksdb parent dir for per-vendor storages (matches what zenohd has bind-mounted)")
	fs.BoolVar(&cfg.ACLReloadFake, "acl-reload-fake", envBool("PORTAL_ACL_RELOAD_FAKE", false), "Edit the config but skip the SIGHUP (dev/test only)")
	fs.StringVar(&cfg.ACLAdminRESTURL, "acl-admin-rest-url", envOr("PORTAL_ACL_ADMIN_REST_URL", "http://goat-zenoh-router:8000"), "Zenoh router admin-REST base URL for F-156 live config reload (empty = disable, fall back to SIGHUP + restart-required)")
	fs.StringVar(&cfg.CertSignBin, "cert-sign-bin", envOr("PORTAL_CERT_SIGN_BIN", ""), "Path to cert-sign binary; empty = look up in PATH")
	fs.StringVar(&cfg.BundleCreateBin, "bundle-create-bin", envOr("PORTAL_BUNDLE_CREATE_BIN", ""), "Path to bundle-create binary; mints the goat-cli .cbor into the vendor tarball; empty = omit the .cbor")
	fs.BoolVar(&cfg.CertSignFake, "cert-sign-fake", envBool("PORTAL_CERT_SIGN_FAKE", false), "Produce stub cert/key/tarball without invoking cert-sign (dev/test)")
	fs.StringVar(&cfg.CABundleDir, "ca-bundle-dir", envOr("PORTAL_CA_BUNDLE_DIR", "/etc/goat-zenoh-portal/ca"), "Directory holding root-cert.pem + ca.key.age")
	fs.StringVar(&cfg.AgeIdentityPath, "age-identity", envOr("PORTAL_AGE_IDENTITY", ""), "Path to age identity file (decrypts CA key)")
	fs.StringVar(&cfg.CertSignCAID, "ca-id", envOr("PORTAL_CA_ID", ""), "--ca-id value passed to cert-sign; required unless --cert-sign-fake")
	fs.StringVar(&cfg.CertSignSiteID, "site-id", envOr("PORTAL_SITE_ID", "example-site"), "--site-id (Subject OU) passed to cert-sign")
	fs.StringVar(&cfg.CertSignOrg, "cert-org", envOr("PORTAL_CERT_SIGN_ORG", ""), "--org (Subject O) passed to cert-sign; empty = omit the flag and take cert-sign's built-in default. The role sets it from goat_cert_organization")
	fs.StringVar(&cfg.CertSignURIPrefix, "uri-prefix", envOr("PORTAL_URI_PREFIX", "urn:goat:example:org="), "URI-SAN prefix; <prefix><principal> is the minted SAN. Per-goatnet, e.g. 'urn:goat:<site>:org='; the role sets it on every goatnet")
	fs.StringVar(&cfg.CertSignCNSuffix, "cn-suffix", envOr("PORTAL_CERT_SIGN_CN_SUFFIX", "-trial-peer"), "per-vendor-mode leaf CN suffix (legacy '-trial-peer'); slot-pool mode ignores it (CN = bare anchor)")
	fs.StringVar(&cfg.CertSignDNSSuffix, "dns-suffix", envOr("PORTAL_CERT_SIGN_DNS_SUFFIX", "example.peer"), "DNS-SAN suffix; SAN is client.<principal>.<suffix> (per-goatnet, e.g. '<site>.peer')")
	fs.StringVar(&cfg.CARootCert, "nova-root-cert", envOr("PORTAL_NOVA_ROOT_CERT", ""), "Legacy name of --ca-root-cert; wins when both are set")
	var caRootCertAlias string
	fs.StringVar(&caRootCertAlias, "ca-root-cert", envOr("PORTAL_CA_ROOT_CERT", ""), "Path to CA root cert PEM (bundled into onboarding tarball)")
	// goat-cli compiles in no CA root, so the recipient of a .cbor needs the
	// matching public key. Same tarball, same channel — the key verifies the
	// bundle; it does not authenticate the channel, and NOTES.md says so.
	fs.StringVar(&cfg.BundleCAPubkey, "bundle-ca-pubkey", envOr("PORTAL_BUNDLE_CA_PUBKEY", ""), "Path to the PUBLIC key of the CA that signs the goat-cli .cbor; shipped in the onboarding tarball for `goat ca add`. Empty = omit.")
	fs.StringVar(&cfg.OnboardingPacket, "onboarding-packet", envOr("PORTAL_ONBOARDING_PACKET", ""), "Path to community-onboarding.md (bundled into onboarding tarball)")
	fs.StringVar(&cfg.OnboardingPacketName, "onboarding-packet-name", envOr("PORTAL_ONBOARDING_PACKET_NAME", "zenoh-trial-onboarding.md"), "in-tarball filename for the onboarding packet (per-goatnet, e.g. '<site>-fabric-onboarding.md')")
	fs.StringVar(&cfg.OnboardingTarballStem, "onboarding-tarball-stem", envOr("PORTAL_ONBOARDING_TARBALL_STEM", "goat-onboarding"), "filename stem for the minted onboarding tarball (per-goatnet, e.g. '<site>-onboarding')")
	fs.StringVar(&cfg.OnboardingRootCertName, "onboarding-root-cert-name", envOr("PORTAL_ONBOARDING_ROOT_CERT_NAME", "ca-root.pem"), "in-tarball filename for the CA root cert (per-goatnet, e.g. '<site>-ca-root.pem')")
	fs.StringVar(&cfg.VendorBundleDir, "vendor-bundle-dir", envOr("PORTAL_VENDOR_BUNDLE_DIR", "/var/lib/goat-zenoh-portal/bundles"), "Directory for minted vendor tarballs")
	fs.StringVar(&cfg.RecipientKeysDir, "recipient-keys-dir", envOr("PORTAL_RECIPIENT_KEYS_DIR", "/var/lib/goat-zenoh-portal/recipient-keys"), "By-anchor PUBLIC recipient-cert store: mint drops <anchor>.pem here, /api/access/recipient-cert serves it (U7 publish-my-key). Empty disables")
	fs.StringVar(&cfg.SchemaDir, "schema-dir", envOr("PORTAL_SCHEMA_DIR", "/var/lib/goat-zenoh-portal/schemas"), "Directory for uploaded schema bodies (Block 85)")
	fs.StringVar(&cfg.OperatorAPIKey, "operator-api-key", envOr("PORTAL_OPERATOR_API_KEY", ""), "Operator super-user API key (Bearer token); resolves to the default 'operator' handle")
	var operatorAPIKeysRaw string
	fs.StringVar(&operatorAPIKeysRaw, "operator-api-keys", envOr("PORTAL_OPERATOR_API_KEYS", ""), "Break-glass and service operator keys as 'handle1:key1,handle2:key2' (attributes audit to a named handle). Personal keys belong in the console-managed directory; a console revocation tombstone refuses a key pinned here (GHSA-2w7v)")
	fs.StringVar(&cfg.OperatorAPIKeysDir, "operator-api-keys-dir", envOr("PORTAL_OPERATOR_API_KEYS_DIR", ""), "On-host dir of SERVICE operator keys ('handle:key' lines) merged into the env keys; decouples machine credentials (e.g. onboard-runner) from the deploy env so a redeploy can't drop them. Empty = disabled")
	fs.StringVar(&cfg.OperatorAPIKeysRevokedLedger, "operator-api-keys-revoked-ledger", envOr("PORTAL_OPERATOR_API_KEYS_REVOKED_LEDGER", ""), "File that records every operator-key revocation read from a tombstone, outside the key dir, so a missing or empty dir never re-accepts a revoked env key. Empty = a dotfile beside the key dir")
	fs.StringVar(&cfg.OperatorAPIKeysReloadInterval, "operator-api-keys-reload", envOr("PORTAL_OPERATOR_API_KEYS_RELOAD", "30s"), "How often to re-read the operator-keys dir so issuing/revoking a key needs no restart. 0 disables (startup-only, the old behaviour)")
	fs.BoolVar(&cfg.OperatorApprovalRequired, "operator-approval", envBool("PORTAL_OPERATOR_APPROVAL_REQUIRED", true), "Require operator approval at vendor registration")
	fs.StringVar(&cfg.EnvelopeDefaultClass, "envelope-default-class", envOr("PORTAL_ENVELOPE_DEFAULT_CLASS", "C2"), "QoS class whose rough baseline seeds a new actor's default throughput envelope (ADR 1045; C2 situational default)")
	fs.StringVar(&cfg.EnvelopeBaselinesJSON, "envelope-baselines", envOr("PORTAL_ENVELOPE_BASELINES", ""), "JSON override of the per-class envelope baseline table (ADR 1045); empty = built-in rough placeholders")
	fs.StringVar(&cfg.PrometheusURL, "prometheus-url", envOr("PORTAL_PROMETHEUS_URL", ""), "Prometheus base URL for swimlane activity counts; empty = counts render as unavailable")
	fs.StringVar(&cfg.ForwardedIdentityHeader, "forwarded-identity-header", envOr("PORTAL_FORWARDED_IDENTITY_HEADER", ""), "HTTP header carrying client identity from Traefik (e.g. X-Forwarded-User)")
	fs.StringVar(&cfg.SunsetDate, "sunset-date", envOr("PORTAL_SUNSET_DATE", ""), "Trial sunset date string for the UI banner")
	fs.StringVar(&cfg.RouterEndpoint, "router-endpoint", envOr("PORTAL_ROUTER_ENDPOINT", ""), "Vendor-facing Zenoh router endpoint (e.g. tls/zenoh.goat.example:7447); baked into vendor tarball + first-publisher.py")
	fs.StringVar(&cfg.PortalPublicURL, "portal-public-url", envOr("PORTAL_PUBLIC_URL", ""), "Vendor-facing portal URL (e.g. https://portal.goat.example); baked into vendor tarball NOTES.md")
	fs.StringVar(&cfg.OnboardPublicURL, "onboard-public-url", envOr("PORTAL_ONBOARD_URL", ""), "OPTIONAL onboarding-engine URL (goat-id-console), e.g. https://onboard.goat.example; baked into minted goat-cli bundles as onboard_endpoint. Empty = CLI portal-falls-back.")
	fs.StringVar(&cfg.FabricName, "fabric-name", envOr("PORTAL_FABRIC_NAME", ""), "fabric_name reported by /api/fabric/config (defaults to the portal product name)")
	fs.StringVar(&cfg.FeedbackChannel, "feedback-channel", envOr("PORTAL_FEEDBACK_CHANNEL", ""), "Vendor-facing feedback channel description (e.g. 'Matrix #goat-trial-feedback')")
	fs.StringVar(&cfg.IntakeBaseURL, "intake-base-url", envOr("PORTAL_INTAKE_BASE_URL", ""), "Public candidate-onboarding front-desk base URL (e.g. https://intake.goat.example); ADR 1062 one-time invite links are built against it. Empty → invite mint returns a relative intake_path only")
	fs.StringVar(&cfg.NotifyConsoleURL, "notify-console-url", envOr("PORTAL_NOTIFY_CONSOLE_URL", ""), "id-console base URL for candidate stage-notification emails (e.g. http://goat-id-console:8080); empty disables the notify channel (onboarding-notifications.md increment 3)")
	fs.StringVar(&cfg.NotifyToken, "notify-token", envOr("PORTAL_NOTIFY_TOKEN", ""), "Shared bearer for the id-console /api/notify server-to-server call; empty disables the notify channel")
	fs.StringVar(&cfg.ConsoleLookupToken, "console-lookup-token", envOr("PORTAL_CONSOLE_LOOKUP_TOKEN", ""), "Bearer the id-console presents for the sponsorship-by-email lookup (ADR 1072); empty falls back to the notify token")
	fs.StringVar(&cfg.KratosAdminURL, "kratos-admin-url", envOr("PORTAL_KRATOS_ADMIN_URL", ""), "Site-Kratos admin URL (e.g. http://kratos:4434); empty disables the per-vendor identity-roster column on /admin/vendor-activity.html")
	fs.StringVar(&cfg.DataLabelAccessDefault, "data-label-access-default", envOr("PORTAL_DATA_LABEL_ACCESS_DEFAULT", "community"), "Per-goatnet access lane an unlabeled producer inherits (ADR 1075): community | org | controlled. a sandbox goatnet = community; operational goatnets choose org/controlled")
	fs.BoolVar(&cfg.GovernBootstrapOpen, "govern-bootstrap-open", envBool("PORTAL_GOVERN_BOOTSTRAP_OPEN", true), "Org data-governance default (ADR 1102): true = any member of a not-yet-nominated org may govern it (kick-start posture; orgs narrow themselves); false = fail-closed to nominated admins only (canonical). An org with active nominations is ALWAYS governed only by its nominees. Default true preserves current behavior")

	// Block 88 vendor-progress swimlane.
	fs.StringVar(&cfg.NetbirdMgmtURL, "netbird-mgmt-url", envOr("PORTAL_NETBIRD_MGMT_URL", ""), "NetBird mgmt API base URL for L2 peer polling (empty = disable)")
	fs.StringVar(&cfg.NetbirdAPIToken, "netbird-api-token", envOrAlias("NOVA_NB_API_TOKEN", "PORTAL_NETBIRD_API_TOKEN", ""), "NetBird API PAT for the mgmt URL (empty = disable poller); env PORTAL_NETBIRD_API_TOKEN (the legacy env name wins when both are set)")
	fs.StringVar(&cfg.GovernReconcileInterval, "govern-reconcile-interval", envOr("PORTAL_GOVERN_RECONCILE_INTERVAL", "5m"), "ADR 1102 governance cutover: how often to re-check for a new zero-admin org to first-member-seed (fail-closed only)")
	fs.StringVar(&cfg.NetbirdPollInterval, "netbird-poll-interval", envOr("PORTAL_NETBIRD_POLL_INTERVAL", "60s"), "Interval between netbird peer polls")

	// ADR 1116 §9 — the machine mint derives auto_groups from the node-class.
	fs.StringVar(&cfg.MeshSitePrefix, "mesh-site-prefix", envOr("PORTAL_MESH_SITE_PREFIX", ""), "This goatnet's NetBird group-name prefix (e.g. GALAXY-PROD), matching netbird_acl_taxonomy.yml. Required to mint machine setup keys")
	fs.StringVar(&cfg.NetbirdLedgerDSN, "netbird-ledger-dsn", envOr("PORTAL_NETBIRD_LEDGER_DSN", ""), "Postgres DSN of NetBird's database for its revocation ledger (rule X5): machine revoke records the machine there, machine mint refuses a machine revoked there (empty = off)")
	fs.BoolVar(&cfg.MeshKeyMintEnabled, "mesh-key-mint-enabled", envBool("PORTAL_MESH_KEY_MINT_ENABLED", false), "ADR 1116 §9: let the machine mint create the NetBird setup key with auto_groups DERIVED from the node-class, instead of a human choosing them. Off = the derived groups are reported and a human still assigns them")
	fs.StringVar(&cfg.MeshKeyTTL, "mesh-key-ttl", envOr("PORTAL_MESH_KEY_TTL", "24h"), "How long a minted machine setup key stays usable — the window to join, not the peer's lifetime")
	fs.StringVar(&cfg.MeshExercisePrefixes, "mesh-exercise-prefixes", envOr("PORTAL_MESH_EXERCISE_PREFIXES", ""), "Exercise name → EX-* group-prefix map (name=EX-PREFIX, comma-separated), rendered from netbird_acl_taxonomy.yml's netbird_exercises. Lets the machine mint scope a key to an exercise's synthetic-site groups")
	fs.StringVar(&cfg.AuditS3CABundle, "audit-s3-ca-bundle", envOr("PORTAL_AUDIT_S3_CA_BUNDLE", ""), "Organization CA PEM for storage HTTPS")
	fs.StringVar(&cfg.AuditS3Endpoint, "audit-s3-endpoint", envOr("PORTAL_AUDIT_S3_ENDPOINT", ""), "MinIO/S3 endpoint hosting the audit-integrity bucket (empty = disable L3/L4)")
	fs.StringVar(&cfg.AuditS3Bucket, "audit-s3-bucket", envOr("PORTAL_AUDIT_S3_BUCKET", "audit-integrity"), "Audit bucket name")
	fs.StringVar(&cfg.AuditS3Region, "audit-s3-region", envOr("PORTAL_AUDIT_S3_REGION", "us-east-1"), "AWS region for SigV4")
	fs.StringVar(&cfg.AuditS3AccessKey, "audit-s3-access-key", envOr("PORTAL_AUDIT_S3_ACCESS_KEY", ""), "S3 access key for the audit bucket (empty = disable L3/L4)")
	fs.StringVar(&cfg.AuditS3SecretKey, "audit-s3-secret-key", envOr("PORTAL_AUDIT_S3_SECRET_KEY", ""), "S3 secret key for the audit bucket (empty = disable L3/L4)")
	fs.StringVar(&cfg.AuditSubscriberID, "audit-subscriber-id", envOr("PORTAL_AUDIT_SUBSCRIBER_ID", "site-A"), "Top-level object-key prefix written by the audit-subscriber")
	fs.StringVar(&cfg.AuditTailInterval, "audit-tail-interval", envOr("PORTAL_AUDIT_TAIL_INTERVAL", "30s"), "Interval between MinIO audit tail pulls")
	fs.StringVar(&cfg.ReplayS3Bucket, "replay-s3-bucket", envOr("PORTAL_REPLAY_S3_BUCKET", ""), "Separate replay bucket; empty disables V2 payload reads")
	fs.StringVar(&cfg.ReplayS3AccessKey, "replay-s3-access-key", envOr("PORTAL_REPLAY_S3_ACCESS_KEY", ""), "Replay-only read identity")
	fs.StringVar(&cfg.ReplayS3SecretKey, "replay-s3-secret-key", envOr("PORTAL_REPLAY_S3_SECRET_KEY", ""), "Replay-only read secret")

	// Block 94 cross-surface deep-link contract (sibling base URLs).
	fs.StringVar(&cfg.SiblingPanoscopeURL, "sibling-panoscope-url", envOr("PORTAL_SIBLING_PANOSCOPE_URL", ""), "Block 94 sibling: panoscope origin (e.g. https://panoscope.goat.example). Empty = no panoscope deep-link.")
	fs.StringVar(&cfg.SiblingStethoscopeURL, "sibling-stethoscope-url", envOr("PORTAL_SIBLING_STETHOSCOPE_URL", ""), "Block 94 sibling: stethoscope origin. Empty = no diagnose-button rendered.")
	fs.StringVar(&cfg.SiblingFlashlightURL, "sibling-flashlight-url", envOr("PORTAL_SIBLING_FLASHLIGHT_URL", ""), "Block 94 sibling: flashlight origin. Empty = no tail-button rendered.")

	// Display-only lexicon (docs/design/portal-lexicon.md). Empty = legacy
	// default wording; a goatnet overrides ProductName/ProductTitle/Org via the
	// ansible role's portal.env. Org alone derives plural + title-case forms.
	durationFlag := func(dst *time.Duration, name, env, usage string) {
		dflt := time.Duration(0)
		if v := os.Getenv(env); v != "" {
			d, err := time.ParseDuration(v)
			if err != nil || d < 0 {
				envErrs = append(envErrs, fmt.Errorf("%s=%q: want a non-negative Go duration such as 10m or 168h", env, v))
			} else {
				dflt = d
			}
		}
		fs.DurationVar(dst, name, dflt, usage)
	}
	durationFlag(&cfg.LeafValidity, "leaf-validity", "PORTAL_LEAF_VALIDITY",
		"How long a vendor or slot client leaf is valid from its mint, cert-sign --validity (0 = 8760h); renewal is an operator rotation")
	durationFlag(&cfg.PeerProbationClosePeriod, "peer-probation-close-period", "PORTAL_PEER_PROBATION_CLOSE_PERIOD",
		"How long a peer must read clean before its probation entry closes (0 = 10m)")
	durationFlag(&cfg.PeerProbationCureWindow, "peer-probation-cure-window", "PORTAL_PEER_PROBATION_CURE_WINDOW",
		"Deadline set on a peer probation entry when it opens; past it the entry is flagged escalated (0 = 168h)")
	durationFlag(&cfg.PeerProbationReminderInterval, "peer-probation-reminder-interval", "PORTAL_PEER_PROBATION_REMINDER_INTERVAL",
		"Least time between two notices to a peer's owner (0 = 48h)")
	fs.StringVar(&cfg.Lexicon.ProductName, "lex-product-name", envOr("PORTAL_LEX_PRODUCT_NAME", ""), "Display lexicon: product name title-prefix (default 'Zenoh Fabric')")
	fs.StringVar(&cfg.Lexicon.ProductTitle, "lex-product-title", envOr("PORTAL_LEX_PRODUCT_TITLE", ""), "Display lexicon: masthead <h1> (default '<ProductName> — <OrgTitle> Portal')")
	fs.StringVar(&cfg.Lexicon.Org, "lex-org", envOr("PORTAL_LEX_ORG", ""), "Display lexicon: top-level-entity noun, singular lowercase (default 'vendor')")
	fs.StringVar(&cfg.Lexicon.Orgs, "lex-orgs", envOr("PORTAL_LEX_ORGS", ""), "Display lexicon: entity noun plural (default '<Org>s')")
	fs.StringVar(&cfg.Lexicon.OrgTitle, "lex-org-title", envOr("PORTAL_LEX_ORG_TITLE", ""), "Display lexicon: entity noun singular title-case (default first-letter-upper of Org)")
	fs.StringVar(&cfg.Lexicon.OrgsTitle, "lex-orgs-title", envOr("PORTAL_LEX_ORGS_TITLE", ""), "Display lexicon: entity noun plural title-case (default first-letter-upper of Orgs)")
	fs.StringVar(&cfg.Lexicon.PanoscopeURL, "lex-panoscope-url", envOr("PORTAL_LEX_PANOSCOPE_URL", ""), "Display lexicon: masthead Panoscope nav link target (the role sets it per goatnet)")

	fs.IntVar(&cfg.CarriageMaxRuleDays, "carriage-max-rule-days", envInt("PORTAL_CARRIAGE_MAX_RULE_DAYS", 90), "Longest a named or temporary pod carriage rule, or a pod's local rule, may run, in days (ADR 1251)")
	fs.IntVar(&cfg.CarriageReactivationDays, "carriage-reactivation-days", envInt("PORTAL_CARRIAGE_REACTIVATION_DAYS", 183), "How long after a carriage rule is archived its owner may reactivate it in one step, in days (ADR 1251)")
	fs.StringVar(&cfg.CarriageRead, "carriage-read", envOr("PORTAL_CARRIAGE_READ", "*/**"), "Comma-separated read set rendered into every pod rule generation (ADR 1251 §7.1); a bare ** is refused")
	fs.StringVar(&cfg.CarriageSignerKey, "carriage-signer-key", envOr("PORTAL_CARRIAGE_SIGNER_KEY", ""), "PEM file holding the ECDSA P-256 key that signs pod rule generations (ADR 1251 §7.1)")
	fs.StringVar(&cfg.CarriageSignerCert, "carriage-signer-cert", envOr("PORTAL_CARRIAGE_SIGNER_CERT", ""), "PEM file holding the certificate pods verify rule generations with (ADR 1251 §7.1)")

	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if len(envErrs) > 0 {
		return nil, errors.Join(envErrs...)
	}
	if cfg.CARootCert == "" {
		cfg.CARootCert = caRootCertAlias
	}
	keys, err := parseOperatorAPIKeys(operatorAPIKeysRaw)
	if err != nil {
		return nil, err
	}
	cfg.OperatorAPIKeys = keys
	store, err := NewOperatorKeyStoreWithLedger(keys, cfg.OperatorAPIKeysDir, cfg.OperatorAPIKeysRevokedLedger)
	if err != nil {
		return nil, err
	}
	cfg.OperatorKeys = store
	cfg.Lexicon.normalize()
	if cfg.FabricName == "" {
		cfg.FabricName = cfg.Lexicon.ProductName
	}
	return cfg, nil
}

// parseOperatorAPIKeys parses the "handle1:key1,handle2:key2" form of
// PORTAL_OPERATOR_API_KEYS into a handle→key map. Whitespace
// around handles, keys, and the comma separators is trimmed; blank
// comma-entries are ignored. A pair without exactly one colon, or with an
// empty handle or key, is a configuration error. A pair under a reserved
// service handle other than id-console (see service_handles.go) is logged and
// skipped.
func parseOperatorAPIKeys(raw string) (map[string]string, error) {
	out := map[string]string{}
	for index, pair := range strings.Split(raw, ",") {
		pair = strings.TrimSpace(pair)
		if pair == "" {
			continue
		}
		idx := strings.IndexByte(pair, ':')
		if idx < 0 || strings.IndexByte(pair[idx+1:], ':') >= 0 {
			return nil, fmt.Errorf("operator-api-keys entry %d must be exactly one handle:key pair", index+1)
		}
		handle := strings.TrimSpace(pair[:idx])
		key := strings.TrimSpace(pair[idx+1:])
		if handle == "" || key == "" {
			return nil, fmt.Errorf("operator-api-keys entry %d has an empty handle or key", index+1)
		}
		if strings.HasPrefix(key, operatorKeyVerifierPrefix) {
			return nil, fmt.Errorf("operator-api-keys entry %d is in the verifier form; environment keys are plaintext", index+1)
		}
		if !envMayHoldOperatorHandle(handle) {
			// A service label the portal trusts to delegate, and this is not
			// where that service's key comes from (GHSA-q7qx). Skipped, not
			// fatal: a typo'd envrc must not stop the portal booting with the
			// keys that are fine. The legacy shared key belongs in
			// PORTAL_OPERATOR_API_KEY.
			slog.Warn("operator-api-keys entry uses a reserved service handle; skipped",
				"entry", index+1, "handle", handle,
				"hint", "service labels are reserved: the shared key goes in PORTAL_OPERATOR_API_KEY, the console key only as exactly id-console; a person's key needs their own handle")
			continue
		}
		out[handle] = key
	}
	return out, nil
}

// Validate returns a non-nil error when the configuration is structurally
// incomplete. Called once at startup; fail fast.
// MinAuditS3SecretKeyLen is the shortest audit storage secret key whose request
// signing key ("AWS4" plus the secret) FIPS mode accepts for HMAC.
const MinAuditS3SecretKeyLen = 10

func (c *Config) Validate() error {
	if c.Listen == "" {
		return errors.New("listen address is required (--listen)")
	}
	if err := c.RequireDSN(); err != nil {
		return err
	}
	switch c.IdentityModel {
	case IdentityModelPerVendor:
		// nothing extra to validate.
	case IdentityModelPerUUID:
		if c.SlotPoolSalt == "" {
			return errors.New("per-uuid-slot-pool requires --slot-pool-salt (must match the router template's zenoh_slot_pool_salt)")
		}
		if c.SlotPoolSize <= 0 {
			return errors.New("per-uuid-slot-pool requires --slot-pool-size > 0 (must equal the router's zenoh_slot_pool_size)")
		}
	default:
		return fmt.Errorf("identity-model %q: must be %q or %q", c.IdentityModel, IdentityModelPerVendor, IdentityModelPerUUID)
	}
	if c.OperatorAPIKey == "" && len(c.OperatorAPIKeys) == 0 {
		return errors.New("operator API key is required (--operator-api-key or --operator-api-keys); without it no one can register vendors")
	}
	if _, err := url.Parse(c.ZenohRest); err != nil && !c.ZenohRestFake {
		return fmt.Errorf("zenoh-rest URL is invalid: %w", err)
	}
	if c.ACLConfigPath == "" {
		return errors.New("acl config path is required (--acl-config)")
	}
	if c.ACLStorageDirPrefix == "" {
		return errors.New("acl storage dir prefix is required (--acl-storage-dir-prefix)")
	}
	if !c.ACLReloadFake && c.ACLContainerName == "" {
		return errors.New("either --acl-container-name must be set OR --acl-reload-fake must be passed")
	}
	switch strings.ToLower(strings.TrimSpace(c.DataLabelAccessDefault)) {
	case "", "community", "org", "controlled":
		// valid (empty resolves to community at read time)
	default:
		return fmt.Errorf("data-label-access-default %q: must be community, org, or controlled (ADR 1075)", c.DataLabelAccessDefault)
	}
	if !c.CertSignFake {
		if c.CABundleDir == "" {
			return errors.New("cert-sign requires --ca-bundle-dir (or pass --cert-sign-fake for dev)")
		}
		if c.AgeIdentityPath == "" {
			return errors.New("cert-sign requires --age-identity (or pass --cert-sign-fake for dev)")
		}
		if c.CARootCert == "" {
			return errors.New("cert-sign requires --ca-root-cert to bundle into vendor tarballs (or --cert-sign-fake)")
		}
		if strings.TrimSpace(c.CertSignCAID) == "" {
			return errors.New("cert-sign requires --ca-id, the id of this goatnet's signing CA (or --cert-sign-fake)")
		}
	}
	// Request signing keys HMAC-SHA256 with "AWS4" plus the secret, and the Go
	// Cryptographic Module in FIPS mode refuses an HMAC key shorter than 112 bits
	// (14 bytes): a shorter secret would fail every signed request.
	if n := len(c.AuditS3SecretKey); n > 0 && n < MinAuditS3SecretKeyLen {
		return fmt.Errorf("audit storage secret key (PORTAL_AUDIT_S3_SECRET_KEY) has %d characters; at least %d are required: request signing keys HMAC-SHA256 with \"AWS4\" plus the secret, and FIPS mode refuses an HMAC key shorter than 14 bytes", n, MinAuditS3SecretKeyLen)
	}
	return nil
}

// envOrAlias reads the legacy env name first, then its neutral alias; the
// legacy name wins when both are set.
func envOrAlias(legacy, alias, dflt string) string {
	return envOr(legacy, envOr(alias, dflt))
}

func envOr(key, dflt string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return dflt
}

func envInt(key string, dflt int) int {
	v := os.Getenv(key)
	if v == "" {
		return dflt
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return dflt
	}
	return n
}

func envDuration(key string, dflt time.Duration) time.Duration {
	v := os.Getenv(key)
	if v == "" {
		return dflt
	}
	d, err := time.ParseDuration(v)
	if err != nil || d <= 0 {
		return dflt
	}
	return d
}

func envBool(key string, dflt bool) bool {
	v := os.Getenv(key)
	if v == "" {
		return dflt
	}
	switch strings.ToLower(v) {
	case "1", "true", "yes", "on":
		return true
	case "0", "false", "no", "off":
		return false
	default:
		return dflt
	}
}

// RequireDSN fails when no registry DSN is configured. When only the SQLite
// path is, it says what to do: the registry is in Postgres only now (ADR 1165
// step A), and the file's rows reach Postgres through store-migrate import.
func (c *Config) RequireDSN() error {
	if strings.TrimSpace(c.DBDSN) != "" {
		return nil
	}
	if strings.TrimSpace(c.DBPath) != "" {
		return fmt.Errorf("PORTAL_DB_DSN (--db-dsn) is not set and PORTAL_DB (--db) is: the portal registry is stored in Postgres only (ADR 1165); import %s with `store-migrate import` and set PORTAL_DB_DSN", c.DBPath)
	}
	return errors.New("registry DSN is required (PORTAL_DB_DSN or --db-dsn)")
}

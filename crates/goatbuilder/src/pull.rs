//! The pull converger: goatbuilder's half (docs/design/goatbuilder-pull-converger-stages.md).
//!
//! The contract the two halves of pull share, the acceptance rule and the
//! status line, is the `goat-pull` crate (ADR 1109 D6 and D7, Accepted): a
//! machine fetches its goatnet's IntentV1 and its detached signature under the
//! goatnet's offline CA, and there is no second signed index.
//!
//! - [`accept`]: `goat_pull::accept` with goatbuilder's signature check,
//!   [`openssl_verifier`].
//! - [`Pull`]: goatbuilder's side of the [`Converger`] trait over a directory
//!   holding the published intent, the CA key the machines hold, and the
//!   machines' status lines.
//!
//! Nothing here reaches a host. `converger::select` does not choose [`Pull`],
//! and a real-host verb still refuses `converger: pull-agent` with GB-307. The
//! on-host agent is `goat-pull-agent`; the registry chain and the selection
//! are later stages.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::time::Duration;

use anyhow::Result;
use serde::Deserialize;

use crate::converger::{Converger, Outcome, Record};

pub use goat_pull::{read_status, Accepted, Refusal, StatusLine, Verdict, Verification};

/// goatbuilder's signature check for [`goat_pull::accept`]: the `openssl dgst
/// -verify` call `pins --check` makes.
pub fn openssl_verifier(raw: &[u8], sig_der: &[u8], spki_pem: &str) -> Verification {
    let Some(openssl) = crate::pins::find_openssl() else {
        return Verification::Unavailable("openssl is not on PATH".into());
    };
    match crate::pins::openssl_verify(&openssl, "pull-accept", raw, sig_der, spki_pem).1 {
        Ok(true) => Verification::Verified,
        Ok(false) => Verification::Failed,
        Err(e) => Verification::Unavailable(format!("openssl did not run: {e}")),
    }
}

/// [`goat_pull::accept`] with goatbuilder's [`openssl_verifier`].
pub fn accept(
    raw: &[u8],
    sig_b64: &str,
    spki_pem: &str,
    own_goatnet: &str,
    last: Option<u64>,
    member: &str,
) -> std::result::Result<Verdict, Refusal> {
    goat_pull::accept(
        raw,
        sig_b64,
        spki_pem,
        own_goatnet,
        last,
        member,
        &openssl_verifier,
    )
}

/// `pull.yaml`: per environment, the CA public key its machines hold and each
/// machine's member group.
#[derive(Debug, Deserialize)]
struct Layout {
    environments: BTreeMap<String, EnvLayout>,
}

#[derive(Debug, Deserialize)]
struct EnvLayout {
    /// The goatnet the environment's machines are in; an intent naming another
    /// is refused.
    goatnet: String,
    /// Relative to the directory.
    ca_key: PathBuf,
    machines: BTreeMap<String, MachineLayout>,
    /// How long `observe_on` waits for the agents; read once when absent.
    #[serde(default)]
    poll: Option<Poll>,
}

/// The agents' timer, in seconds: `interval` and `jitter` as their
/// configuration gives them, and `apply`, the time one tick's plays may take.
/// A machine that has not applied by `interval + jitter + apply` after the
/// first read is pending.
#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Poll {
    interval: u64,
    jitter: u64,
    apply: u64,
}

impl Poll {
    fn deadline(&self) -> Duration {
        Duration::from_secs(
            self.interval
                .saturating_add(self.jitter)
                .saturating_add(self.apply),
        )
    }
}

/// The pause between two reads of the status files while `observe_on` waits.
const REREAD: Duration = Duration::from_secs(5);

#[derive(Debug, Deserialize)]
struct MachineLayout {
    member: String,
}

/// goatbuilder's side of pull over a directory:
///
/// ```text
/// pull.yaml                         environments: <env>: {goatnet, ca_key, machines: {<m>: {member}}, poll: {interval, jitter, apply}}
/// index/<env>/intent.json(.sig)     the published intent, as the machines fetch it
/// status/<env>/<machine>.jsonl      each machine's status lines
/// ```
///
/// `publish` writes nothing: the intent is rendered by `goatbuilder pins` and
/// signed by `intent-sign`, as today. It checks the published intent as a
/// machine would ([`accept`]), for every member group of the environment, and
/// that each member group that runs the component runs the declared ref
/// ([`Converger::check_publish`], which `deploy --dry-run` also runs).
pub struct Pull {
    root: PathBuf,
    layout: Layout,
    /// The serial `publish` accepted, per environment; `observe_on` is done for
    /// a machine only at that serial or later.
    published: BTreeMap<String, u64>,
    /// Per environment and component, the member groups the published intent
    /// runs it on; `observe_on` grades only their machines.
    runs: BTreeMap<(String, String), BTreeSet<String>>,
    /// Pauses between reads while `observe_on` waits; `thread::sleep` outside tests.
    wait: Box<dyn FnMut(Duration)>,
}

impl Pull {
    pub fn open(root: &Path) -> Result<Self> {
        let p = root.join("pull.yaml");
        let text = std::fs::read_to_string(&p)
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", p.display())))?;
        let layout: Layout = serde_yaml::from_str(&text).map_err(|e| {
            goat_errors::coded("GB-024", format!("{}: record unreadable: {e}", p.display()))
        })?;
        Ok(Pull {
            root: root.to_path_buf(),
            layout,
            published: BTreeMap::new(),
            runs: BTreeMap::new(),
            wait: Box::new(std::thread::sleep),
        })
    }

    /// Pause with `wait` instead of sleeping, so a test can tick the agents
    /// and count the time without waiting it out.
    #[cfg(test)]
    fn waiting_with(mut self, wait: impl FnMut(Duration) + 'static) -> Self {
        self.wait = Box::new(wait);
        self
    }

    fn env(&self, env: &str) -> Result<&EnvLayout> {
        self.layout.environments.get(env).ok_or_else(|| {
            goat_errors::coded(
                "GB-255",
                format!("nothing declared for {env}: pull.yaml has no such environment"),
            )
            .into()
        })
    }

    fn status_path(&self, env: &str, machine: &str) -> PathBuf {
        self.root
            .join("status")
            .join(env)
            .join(format!("{machine}.jsonl"))
    }

    /// The newest status line of a machine; `Ok(None)` when it has reported nothing.
    fn newest(&self, env: &str, machine: &str) -> Result<Option<StatusLine>> {
        let path = self.status_path(env, machine);
        if !path.exists() {
            return Ok(None);
        }
        Ok(read_status(&path)?.pop())
    }

    /// The published intent as each member group of the environment accepts
    /// it, checked as its machines would ([`accept`]); GB-383 when a machine
    /// could not verify it or would refuse it.
    fn per_group(&self, env: &str) -> Result<Vec<(String, Accepted)>> {
        let e = self.env(env)?;
        let dir = self.root.join("index").join(env);
        let (intent, sig) = (dir.join("intent.json"), dir.join("intent.json.sig"));
        let read = |p: &Path| {
            std::fs::read(p).map_err(|err| goat_errors::coded("GB-383", format!("{}: {err}: environment {env} has no published intent a machine could verify", p.display())))
        };
        let raw = read(&intent)?;
        let sig = String::from_utf8_lossy(&read(&sig)?).into_owned();
        let pem = std::fs::read_to_string(self.root.join(&e.ca_key)).map_err(|err| {
            goat_errors::coded("GB-383", format!("{}: {err}", e.ca_key.display()))
        })?;
        let mut members: Vec<&str> = e.machines.values().map(|m| m.member.as_str()).collect();
        members.sort_unstable();
        members.dedup();
        members
            .into_iter()
            .map(|member| {
                let a = accept(&raw, &sig, &pem, &e.goatnet, None, member).map_err(|r| goat_errors::coded("GB-383", format!("environment {env}, member group {member}: the published intent would be refused by its machines: {r}")))?;
                Ok((member.to_string(), a.accepted().clone()))
            })
            .collect()
    }

    /// `publish`'s checks: the serial of the published intent and the member
    /// groups that run `reference`, or GB-046 when a member group runs another
    /// ref or none runs the component, GB-383 when the intent cannot be read,
    /// would be refused, or is older than one published before.
    fn checked(
        &self,
        env: &str,
        component: &str,
        reference: &str,
    ) -> Result<(u64, BTreeSet<String>)> {
        let (mut serial, mut runs) = (0, BTreeSet::new());
        for (member, a) in self.per_group(env)? {
            serial = a.serial;
            match a.components.get(component) {
                Some(r) if r == reference => {
                    runs.insert(member);
                }
                Some(r) => {
                    return Err(goat_errors::coded("GB-046", format!("{component} on {env}: the published intent gives member group {member} {r}, not {reference}; a pull deploy publishes only what the signed intent declares")).into());
                }
                None => {}
            }
        }
        if runs.is_empty() {
            return Err(goat_errors::coded(
                "GB-046",
                format!("{component} on {env}: no member group runs it in the published intent"),
            )
            .into());
        }
        if let Some(&before) = self.published.get(env) {
            if serial < before {
                return Err(goat_errors::coded("GB-383", format!("environment {env}: the published intent's serial {serial} is lower than serial {before}, published before")).into());
            }
        }
        Ok((serial, runs))
    }

    /// One read of each machine's newest status line.
    fn read_once(
        &self,
        env: &str,
        component: &str,
        reference: &str,
        machines: &[String],
        at: u64,
    ) -> BTreeMap<String, Outcome> {
        machines
            .iter()
            .map(|machine| {
                let outcome = match self.newest(env, machine) {
                    Err(_) => Outcome::Unknown,
                    Ok(Some(s))
                        if s.action == "applied"
                            && s.serial >= at
                            && s.components.get(component).map(String::as_str)
                                == Some(reference) =>
                    {
                        Outcome::Converged
                    }
                    Ok(_) => Outcome::Pending,
                };
                (machine.clone(), outcome)
            })
            .collect()
    }

    /// The machines of the member groups in `runs`, in name order.
    fn machines_of(&self, env: &str, runs: &BTreeSet<String>) -> Vec<String> {
        self.env(env)
            .map(|e| {
                e.machines
                    .iter()
                    .filter(|(_, m)| runs.contains(&m.member))
                    .map(|(name, _)| name.clone())
                    .collect()
            })
            .unwrap_or_default()
    }
}

impl Converger for Pull {
    fn machines(&self, env: &str) -> Vec<String> {
        self.env(env)
            .map(|e| e.machines.keys().cloned().collect())
            .unwrap_or_default()
    }

    /// The machines of the member groups the published intent runs the
    /// component on. When the intent cannot be read or verified, every machine:
    /// `publish` reports that intent with GB-383.
    fn machines_for(&self, env: &str, component: &str) -> Vec<String> {
        match self.per_group(env) {
            Ok(groups) => self.machines_of(
                env,
                &groups
                    .into_iter()
                    .filter(|(_, a)| a.components.contains_key(component))
                    .map(|(member, _)| member)
                    .collect(),
            ),
            Err(_) => self.machines(env),
        }
    }

    fn check_publish(&self, env: &str, component: &str, reference: &str) -> Result<()> {
        self.checked(env, component, reference).map(|_| ())
    }

    fn publish(
        &mut self,
        env: &str,
        component: &str,
        reference: &str,
        _actor: &str,
    ) -> Result<u64> {
        let (serial, runs) = self.checked(env, component, reference)?;
        self.published.insert(env.to_string(), serial);
        self.runs
            .insert((env.to_string(), component.to_string()), runs);
        Ok(serial)
    }

    /// Each machine's newest status line; no play runs. Converged when it
    /// applied `reference` at the published serial or later; pending when it
    /// has not reported, or reports an older serial, another ref, or a refusal
    /// or failure; unknown when its status file cannot be read. Only machines
    /// of the member groups that run the component are graded (those `publish`
    /// found, or before a `publish`, [`Converger::machines_for`]); a machine
    /// whose group does not run it is not observed.
    ///
    /// With `poll` in `pull.yaml`, the files are read again every [`REREAD`]
    /// until every machine is converged or the pauses add up to the deadline
    /// (`interval + jitter + apply`); the last read is the answer. Without it,
    /// they are read once.
    fn observe_on(
        &mut self,
        env: &str,
        component: &str,
        reference: &str,
        only: Option<&[String]>,
    ) -> Result<BTreeMap<String, Outcome>> {
        let at = self.published.get(env).copied().unwrap_or(0);
        self.env(env)?;
        let machines = match self.runs.get(&(env.to_string(), component.to_string())) {
            Some(runs) => self.machines_of(env, runs),
            None => self.machines_for(env, component),
        };
        let machines: Vec<String> = machines
            .into_iter()
            .filter(|m| only.map(|o| o.contains(m)).unwrap_or(true))
            .collect();
        let deadline = self
            .env(env)?
            .poll
            .map(|p| p.deadline())
            .unwrap_or_default();
        let mut waited = Duration::ZERO;
        loop {
            let out = self.read_once(env, component, reference, &machines, at);
            if waited >= deadline || out.values().all(|o| *o == Outcome::Converged) {
                return Ok(out);
            }
            let pause = REREAD.min(deadline - waited);
            (self.wait)(pause);
            waited += pause;
        }
    }

    /// The machine's newest `applied` line that names the component: what it
    /// runs. A later refusal or failure leaves that in force.
    fn read_record(&self, env: &str, machine: &str, component: &str) -> Result<Option<Record>> {
        let path = self.status_path(env, machine);
        if !path.exists() {
            return Ok(None);
        }
        Ok(read_status(&path)?
            .into_iter()
            .rev()
            .find(|s| s.action == "applied" && s.components.contains_key(component))
            .map(|s| Record {
                ts: s.ts,
                component: component.to_string(),
                reference: s.components[component].clone(),
                action: s.action,
                serial: s.serial,
                actor: String::new(),
            }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::converger::{Converge, Declarations, Target};
    use std::process::Command;

    const OLD: &str = "ghcr.io/o/portal:v1@sha256:1111";
    const NEW: &str = "ghcr.io/o/portal:v2@sha256:2222";

    /// A CA key pair made with openssl, as the goatnet CA's stand-in.
    struct Ca {
        dir: tempfile::TempDir,
    }

    impl Ca {
        fn new() -> Self {
            let dir = tempfile::tempdir().unwrap();
            let key = dir.path().join("ca.key");
            run(&[
                "ecparam",
                "-name",
                "prime256v1",
                "-genkey",
                "-noout",
                "-out",
                key.to_str().unwrap(),
            ]);
            run(&[
                "ec",
                "-in",
                key.to_str().unwrap(),
                "-pubout",
                "-out",
                dir.path().join("ca.pem").to_str().unwrap(),
            ]);
            Ca { dir }
        }
        fn pem(&self) -> String {
            std::fs::read_to_string(self.dir.path().join("ca.pem")).unwrap()
        }
        /// base64 DER, as intent-sign writes intent.json.sig.
        fn sign(&self, body: &[u8]) -> String {
            use base64::Engine;
            let (b, der) = (
                self.dir.path().join("body"),
                self.dir.path().join("sig.der"),
            );
            std::fs::write(&b, body).unwrap();
            run(&[
                "dgst",
                "-sha256",
                "-sign",
                self.dir.path().join("ca.key").to_str().unwrap(),
                "-out",
                der.to_str().unwrap(),
                b.to_str().unwrap(),
            ]);
            base64::engine::general_purpose::STANDARD.encode(std::fs::read(der).unwrap()) + "\n"
        }
    }

    fn run(args: &[&str]) {
        let o = Command::new("openssl").args(args).output().unwrap();
        assert!(
            o.status.success(),
            "openssl {args:?}: {}",
            String::from_utf8_lossy(&o.stderr)
        );
    }

    /// An IntentV1 in the shape `pins` renders: dev_core runs `portal`, dev_obs does not.
    fn intent(serial: u64, portal: &str) -> Vec<u8> {
        let doc = serde_json::json!({
            "format": "goat-intent-v1",
            "goatnet": "dev",
            "members": ["dev_core", "dev_obs"],
            "serial": serial,
            "content_hash": format!("sha256:{serial:064}"),
            "components": [{
                "name": "portal",
                "var": "portal_image",
                "artifact_type": "image",
                "members": {
                    "dev_core": {"state": "resolved", "value": portal},
                    "dev_obs": {"state": "absent", "declared": {"scope": "dev_obs", "reason": "not run on obs"}}
                }
            }]
        });
        crate::pins::canonical_json(&doc).into_bytes()
    }

    #[test]
    fn a_signed_intent_is_applied_with_the_member_s_refs_alone() {
        let ca = Ca::new();
        let raw = intent(7, NEW);
        let v = accept(&raw, &ca.sign(&raw), &ca.pem(), "dev", Some(6), "dev_core").unwrap();
        let Verdict::Apply(a) = v else {
            panic!("{v:?}")
        };
        assert_eq!((a.goatnet.as_str(), a.serial), ("dev", 7));
        assert_eq!(
            a.components,
            BTreeMap::from([("portal".to_string(), NEW.to_string())])
        );
        let obs = accept(&raw, &ca.sign(&raw), &ca.pem(), "dev", None, "dev_obs").unwrap();
        assert!(
            obs.accepted().components.is_empty(),
            "an absent cell is not run: {obs:?}"
        );
    }

    #[test]
    fn the_signature_is_checked_before_the_document_is_read() {
        let (ca, other) = (Ca::new(), Ca::new());
        let raw = intent(7, NEW);
        let sig = ca.sign(&raw);
        // One changed byte, and a body that is not even JSON: both fail on the signature.
        let mut changed = raw.clone();
        let i = changed.len() - 3;
        changed[i] ^= 1;
        assert!(matches!(
            accept(&changed, &sig, &ca.pem(), "dev", None, "dev_core"),
            Err(Refusal::Unverified(_))
        ));
        assert!(matches!(
            accept(b"not json", &sig, &ca.pem(), "dev", None, "dev_core"),
            Err(Refusal::Unverified(_))
        ));
        // Signed by another key.
        assert!(matches!(
            accept(&raw, &other.sign(&raw), &ca.pem(), "dev", None, "dev_core"),
            Err(Refusal::Unverified(_))
        ));
        // A signature that is not base64, and a key that is not a public key.
        assert!(matches!(
            accept(&raw, "%%%", &ca.pem(), "dev", None, "dev_core"),
            Err(Refusal::Unverified(_))
        ));
        assert!(matches!(
            accept(&raw, &sig, "no key", "dev", None, "dev_core"),
            Err(Refusal::Unverified(_))
        ));
        // A signed body that is not an intent is refused only after it verifies.
        let junk = b"{\"format\": \"something-else\"}\n".to_vec();
        assert!(matches!(
            accept(&junk, &ca.sign(&junk), &ca.pem(), "dev", None, "dev_core"),
            Err(Refusal::Malformed(_))
        ));
    }

    #[test]
    fn a_lower_serial_is_refused_and_the_same_serial_is_already_applied() {
        let ca = Ca::new();
        let raw = intent(7, NEW);
        let sig = ca.sign(&raw);
        assert_eq!(
            accept(&raw, &sig, &ca.pem(), "dev", Some(8), "dev_core"),
            Err(Refusal::Older { serial: 7, last: 8 })
        );
        assert!(matches!(
            accept(&raw, &sig, &ca.pem(), "dev", Some(7), "dev_core"),
            Ok(Verdict::AlreadyApplied(_))
        ));
        assert!(matches!(
            accept(&raw, &sig, &ca.pem(), "dev", None, "dev_core"),
            Ok(Verdict::Apply(_))
        ));
    }

    #[test]
    fn an_intent_for_another_goatnet_is_refused() {
        // Signed by a CA key the machine holds, but naming another goatnet.
        let ca = Ca::new();
        let raw = intent(7, NEW);
        let r = accept(&raw, &ca.sign(&raw), &ca.pem(), "prod", None, "dev_core").unwrap_err();
        assert_eq!(
            r,
            Refusal::OtherGoatnet {
                intent: "dev".into(),
                machine: "prod".into()
            }
        );
        assert!(r.to_string().contains("in goatnet prod"), "{r}");
    }

    #[test]
    fn a_member_group_the_intent_does_not_list_is_refused() {
        let ca = Ca::new();
        let raw = intent(7, NEW);
        let r = accept(&raw, &ca.sign(&raw), &ca.pem(), "dev", None, "prod_core").unwrap_err();
        assert_eq!(
            r,
            Refusal::NotAMember {
                goatnet: "dev".into(),
                member: "prod_core".into()
            }
        );
        assert!(
            r.to_string()
                .contains("does not list member group prod_core"),
            "{r}"
        );
    }

    /// A pull directory: dev has core1 and core2 (dev_core) and obs1 (dev_obs),
    /// and the published intent is serial 7 with portal at NEW.
    fn world(ca: &Ca) -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        let w = |rel: &str, body: &[u8]| {
            let p = t.path().join(rel);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(p, body).unwrap();
        };
        w("pull.yaml", b"environments:\n  dev:\n    goatnet: dev\n    ca_key: keys/dev-ca.pem\n    machines:\n      core1: { member: dev_core }\n      core2: { member: dev_core }\n      obs1: { member: dev_obs }\n");
        w("keys/dev-ca.pem", ca.pem().as_bytes());
        let raw = intent(7, NEW);
        w("index/dev/intent.json", &raw);
        w("index/dev/intent.json.sig", ca.sign(&raw).as_bytes());
        t
    }

    fn report(t: &Path, machine: &str, line: &StatusLine) {
        let p = t.join("status/dev").join(format!("{machine}.jsonl"));
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        let mut text = std::fs::read_to_string(&p).unwrap_or_default();
        text.push_str(&(serde_json::to_string(line).unwrap() + "\n"));
        std::fs::write(p, text).unwrap();
    }

    /// What a machine of `member` writes after applying the intent at `serial`.
    fn applied(serial: u64, member: &str, portal: Option<&str>) -> StatusLine {
        let components = portal
            .map(|r| BTreeMap::from([("portal".to_string(), r.to_string())]))
            .unwrap_or_default();
        StatusLine::applied(
            "2026-12-08T00:00:00Z",
            member,
            &Accepted {
                goatnet: "dev".into(),
                serial,
                content_hash: String::new(),
                components,
                vars: BTreeMap::new(),
            },
        )
    }

    #[test]
    fn publish_returns_the_signed_serial_and_refuses_what_the_intent_does_not_declare() {
        let ca = Ca::new();
        let t = world(&ca);
        let mut p = Pull::open(t.path()).unwrap();
        assert_eq!(p.publish("dev", "portal", NEW, "tester").unwrap(), 7);
        let code = |e: anyhow::Error| {
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone())
        };
        assert_eq!(
            code(p.publish("dev", "portal", OLD, "tester").unwrap_err()).as_deref(),
            Some("GB-046")
        );
        assert_eq!(
            code(p.publish("dev", "netvis", NEW, "tester").unwrap_err()).as_deref(),
            Some("GB-046")
        );
        // An intent whose signature its machines would refuse is never published.
        std::fs::write(t.path().join("index/dev/intent.json"), intent(8, NEW)).unwrap();
        let e = p.publish("dev", "portal", NEW, "tester").unwrap_err();
        assert!(
            format!("{e:#}").contains("would be refused by its machines"),
            "{e:#}"
        );
        assert_eq!(code(e).as_deref(), Some("GB-383"));
    }

    #[test]
    fn publish_refuses_a_serial_lower_than_one_it_published() {
        let ca = Ca::new();
        let t = world(&ca);
        let mut p = Pull::open(t.path()).unwrap();
        assert_eq!(p.publish("dev", "portal", NEW, "tester").unwrap(), 7);
        let raw = intent(6, NEW);
        std::fs::write(t.path().join("index/dev/intent.json"), &raw).unwrap();
        std::fs::write(t.path().join("index/dev/intent.json.sig"), ca.sign(&raw)).unwrap();
        let e = p.publish("dev", "portal", NEW, "tester").unwrap_err();
        assert!(format!("{e:#}").contains("lower than serial 7"), "{e:#}");
    }

    #[test]
    fn observe_reads_each_machine_s_status_line() {
        let ca = Ca::new();
        let t = world(&ca);
        let mut p = Pull::open(t.path()).unwrap();
        // Before any publish, the published intent says who runs portal.
        assert_eq!(p.machines_for("dev", "portal"), ["core1", "core2"]);
        assert!(!p
            .observe("dev", "portal", NEW)
            .unwrap()
            .contains_key("obs1"));
        p.publish("dev", "portal", NEW, "tester").unwrap();
        // core1 applied serial 7; core2 still reports serial 6 at the old ref;
        // obs1's group (dev_obs) does not run portal, so it is not observed.
        // Then core2's file is corrupted.
        let o = p.observe("dev", "portal", NEW).unwrap();
        assert_eq!(o["core1"], Outcome::Pending, "no line yet: {o:?}");
        report(t.path(), "core1", &applied(7, "dev_core", Some(NEW)));
        report(t.path(), "core2", &applied(6, "dev_core", Some(OLD)));
        let o = p.observe("dev", "portal", NEW).unwrap();
        assert_eq!(o["core1"], Outcome::Converged);
        assert_eq!(o["core2"], Outcome::Pending);
        assert!(!o.contains_key("obs1"), "{o:?}");
        // A refusal after an applied line is pending, and the record stays the applied one.
        let refused = StatusLine {
            action: "refused".into(),
            components: BTreeMap::new(),
            detail: "not applied: serial 5 is lower than serial 7, the last applied".into(),
            serial: 5,
            ..applied(5, "dev_core", None)
        };
        report(t.path(), "core1", &refused);
        assert_eq!(
            p.observe("dev", "portal", NEW).unwrap()["core1"],
            Outcome::Pending
        );
        assert_eq!(
            p.read_record("dev", "core1", "portal")
                .unwrap()
                .unwrap()
                .reference,
            NEW
        );
        std::fs::write(t.path().join("status/dev/core2.jsonl"), "not a line\n").unwrap();
        assert_eq!(
            p.observe_on("dev", "portal", NEW, Some(&["core2".to_string()]))
                .unwrap(),
            BTreeMap::from([("core2".to_string(), Outcome::Unknown)])
        );
        assert!(p.read_record("dev", "core2", "portal").is_err());
        assert!(p.read_record("dev", "obs1", "portal").unwrap().is_none());
    }

    struct Portal;

    impl Declarations for Portal {
        fn environment(&self, _env: &str) -> Result<()> {
            Ok(())
        }
        fn components_on(&self, _env: &str, _only: Option<&str>) -> Vec<String> {
            vec!["portal".into()]
        }
        fn declared_ref(&self, _env: &str, _component: &str) -> Result<String> {
            Ok(NEW.into())
        }
        fn scope(&self, _component: &str) -> Option<Vec<String>> {
            None
        }
    }

    /// The verbs' default steps drive the pull converger unchanged: deploy
    /// publishes, observes and reads every record back; status and verify grade
    /// each machine from its status line. The declarations give no scope, so
    /// plan, status and verify take the machines from `machines_for`: obs1's
    /// group does not run portal and no verb grades it.
    #[test]
    fn deploy_status_and_verify_run_through_the_pull_converger() {
        let ca = Ca::new();
        let t = world(&ca);
        report(t.path(), "core1", &applied(7, "dev_core", Some(NEW)));
        report(t.path(), "core2", &applied(6, "dev_core", Some(OLD)));
        let mut target = Target::Converger {
            conv: Box::new(Pull::open(t.path()).unwrap()),
            decl: Box::new(Portal),
        };
        let req = Converge {
            env: "dev",
            component: Some("portal"),
            group: None,
            node: None,
            actor: "tester",
            dry_run: false,
            verify_only: false,
            frozen: false,
            ladder: Default::default(),
        };

        let plan = target
            .deploy(&Converge {
                dry_run: true,
                ..req
            })
            .unwrap();
        assert!(
            plan.ok && plan.checks[0].detail.contains("2 machine(s): core1 core2"),
            "{:?}",
            plan.checks
        );

        let d = target.deploy(&req).unwrap();
        let rows: Vec<(&str, bool)> = d.checks.iter().map(|c| (c.name.as_str(), c.ok)).collect();
        assert_eq!(
            rows,
            [
                ("dev/portal/publish", true),
                ("dev/core1/portal", true),
                ("dev/core2/portal", false)
            ]
        );
        assert!(
            d.checks[0].detail.starts_with("serial 7"),
            "{:?}",
            d.checks[0]
        );
        assert_eq!(d.exit, crate::EXIT_NOT_CONVERGED);

        let s = target.status("dev", None).unwrap();
        let m: Vec<(&str, &str, &str)> = s
            .machines
            .as_ref()
            .unwrap()
            .iter()
            .map(|m| (m.host.as_str(), m.state, m.reason))
            .collect();
        assert_eq!(
            m,
            [
                ("core1", "converged", "declared"),
                ("core2", "pending", "other-ref")
            ]
        );
        assert_eq!(target.verify(&req).unwrap().machines, s.machines);

        report(t.path(), "core2", &applied(7, "dev_core", Some(NEW)));
        let s = target.status("dev", None).unwrap();
        assert!(s.machines.unwrap().iter().all(|m| m.state == "converged"));

        // Deploy again: core1 and core2 have applied, obs1 does not run portal,
        // so the deploy converges and agrees with status.
        let d = target.deploy(&req).unwrap();
        let rows: Vec<(&str, bool)> = d.checks.iter().map(|c| (c.name.as_str(), c.ok)).collect();
        assert_eq!(
            rows,
            [
                ("dev/portal/publish", true),
                ("dev/core1/portal", true),
                ("dev/core2/portal", true)
            ]
        );
        assert_eq!(d.exit, crate::EXIT_OK, "{:?}", d.checks);
    }

    /// Declarations giving each named component its ref.
    struct Declared(BTreeMap<String, String>);

    impl Declarations for Declared {
        fn environment(&self, _env: &str) -> Result<()> {
            Ok(())
        }
        fn components_on(&self, _env: &str, _only: Option<&str>) -> Vec<String> {
            self.0.keys().cloned().collect()
        }
        fn declared_ref(&self, _env: &str, component: &str) -> Result<String> {
            Ok(self.0[component].clone())
        }
    }

    /// A converger with the trait's default `check_publish`, as the push
    /// convergers have.
    struct Accepting;

    impl Converger for Accepting {
        fn machines(&self, _env: &str) -> Vec<String> {
            vec!["core1".into()]
        }
        fn publish(
            &mut self,
            _env: &str,
            _component: &str,
            _reference: &str,
            _actor: &str,
        ) -> Result<u64> {
            Ok(1)
        }
        fn observe_on(
            &mut self,
            _env: &str,
            _component: &str,
            _reference: &str,
            _only: Option<&[String]>,
        ) -> Result<BTreeMap<String, Outcome>> {
            Ok(BTreeMap::new())
        }
        fn read_record(
            &self,
            _env: &str,
            _machine: &str,
            _component: &str,
        ) -> Result<Option<Record>> {
            Ok(None)
        }
    }

    fn request(component: &str, dry_run: bool) -> Converge<'_> {
        Converge {
            env: "dev",
            component: Some(component),
            group: None,
            node: None,
            actor: "tester",
            dry_run,
            verify_only: false,
            frozen: false,
            ladder: Default::default(),
        }
    }

    /// A component no member group runs, and one whose declared ref differs
    /// from the intent's: the dry run gives a failing row with the code and
    /// message `publish` refuses with, and exits as the deploy would. A
    /// converger with the default `check_publish` plans both unchanged.
    #[test]
    fn the_dry_run_refuses_what_publish_refuses() {
        let ca = Ca::new();
        let t = world(&ca);
        for (component, declared) in [("netvis", NEW), ("portal", OLD)] {
            let decl = Declared(BTreeMap::from([(
                component.to_string(),
                declared.to_string(),
            )]));
            let mut p = Pull::open(t.path()).unwrap();
            let plan = crate::converger::plan_with(&p, &decl, &request(component, true)).unwrap();
            let e = p.publish("dev", component, declared, "tester").unwrap_err();
            let code = e
                .downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone());
            assert_eq!(code.as_deref(), Some("GB-046"), "{e:#}");
            assert_eq!(plan.checks.len(), 1, "{:?}", plan.checks);
            assert!(!plan.checks[0].ok);
            assert_eq!(plan.checks[0].detail, format!("GB-046: {e:#}"));
            let deploy_exit = goat_errors::explain("GB-046")
                .and_then(|x| x.exit)
                .unwrap_or(crate::EXIT_USAGE);
            assert_eq!(plan.exit, deploy_exit);
            assert!(!plan.ok);

            let pushed =
                crate::converger::plan_with(&Accepting, &decl, &request(component, true)).unwrap();
            assert!(
                pushed.ok && pushed.checks[0].detail.starts_with("DRY: would publish"),
                "{:?}",
                pushed.checks
            );
        }
    }

    /// The agent's configuration for `machine`, ticking against the pull
    /// directory: it reads `index/dev`, and its status file is the one `Pull`
    /// reads for it (stage 3 carries it there; here a link).
    fn agent(t: &Path, machine: &str) -> goat_pull_agent::agent::Config {
        let home = t.join("agents").join(machine);
        for d in ["state", "ansible"] {
            std::fs::create_dir_all(home.join(d)).unwrap();
        }
        std::fs::create_dir_all(t.join("status/dev")).unwrap();
        std::os::unix::fs::symlink(
            home.join("state/status.jsonl"),
            t.join("status/dev").join(format!("{machine}.jsonl")),
        )
        .unwrap();
        // `true` stands in for ansible-playbook: every play finishes.
        serde_yaml::from_str(&format!(
            "goatnet: dev\nmember: dev_core\nmachine: {machine}\nca_key: {t}/keys/dev-ca.pem\nsource: {t}/index/dev\nstate_dir: {h}/state\nansible: {{dir: {h}/ansible, inventory: {h}/ansible/inventory.yml, playbook: \"true\"}}\nplays: {{portal: portal-deploy.yml}}\ninterval: 300\njitter: 60\n",
            t = t.display(),
            h = home.display()
        ))
        .unwrap()
    }

    /// A deploy over `pull.yaml` with `poll` (deadline 300 + 60 + 600 s): at
    /// the first pause, the agents in `ticking` tick once. Returns the report
    /// and the seconds paused.
    fn deploy_while(ticking: &[&str]) -> (crate::Report, u64) {
        let ca = Ca::new();
        let t = world(&ca);
        let yaml = t.path().join("pull.yaml");
        let text = std::fs::read_to_string(&yaml).unwrap();
        std::fs::write(
            &yaml,
            text + "    poll: { interval: 300, jitter: 60, apply: 600 }\n",
        )
        .unwrap();
        let agents: Vec<_> = ["core1", "core2"]
            .iter()
            .map(|m| (*m, agent(t.path(), m)))
            .collect();
        let ticking: Vec<_> = agents
            .into_iter()
            .filter(|(m, _)| ticking.contains(m))
            .map(|(_, c)| c)
            .collect();
        let paused = std::rc::Rc::new(std::cell::Cell::new(Duration::ZERO));
        let seen = paused.clone();
        let conv = Pull::open(t.path()).unwrap().waiting_with(move |d| {
            if seen.get().is_zero() {
                for cfg in &ticking {
                    let deps = goat_pull_agent::agent::Deps {
                        now: chrono::Utc::now(),
                        verify: &openssl_verifier,
                    };
                    let tick = goat_pull_agent::agent::tick(cfg, &deps).unwrap();
                    assert_eq!(tick, goat_pull_agent::agent::Tick::Applied(7));
                }
            }
            seen.set(seen.get() + d);
        });
        let mut target = Target::Converger {
            conv: Box::new(conv),
            decl: Box::new(Portal),
        };
        let report = target.deploy(&request("portal", false)).unwrap();
        (report, paused.get().as_secs())
    }

    /// `Target::Converger` with `Pull` over the agents' own status files:
    /// deploy publishes, core1 and core2 tick, and the deploy reports them
    /// converged after one pause. With core2's tick held back, the deploy waits
    /// out the deadline and exits 3 with core2 pending.
    #[test]
    fn deploy_converges_as_the_agent_ticks() {
        let rows = |r: &crate::Report| -> Vec<(String, bool)> {
            r.checks.iter().map(|c| (c.name.clone(), c.ok)).collect()
        };

        let (d, paused) = deploy_while(&["core1", "core2"]);
        assert_eq!(
            rows(&d),
            [
                ("dev/portal/publish".to_string(), true),
                ("dev/core1/portal".to_string(), true),
                ("dev/core2/portal".to_string(), true)
            ]
        );
        assert_eq!(d.exit, crate::EXIT_OK, "{:?}", d.checks);
        assert_eq!(paused, REREAD.as_secs());

        let (d, paused) = deploy_while(&["core1"]);
        assert_eq!(
            rows(&d),
            [
                ("dev/portal/publish".to_string(), true),
                ("dev/core1/portal".to_string(), true),
                ("dev/core2/portal".to_string(), false)
            ]
        );
        assert!(
            d.checks[2].detail.starts_with("pending"),
            "{:?}",
            d.checks[2]
        );
        assert_eq!(d.exit, crate::EXIT_NOT_CONVERGED);
        assert_eq!(paused, 300 + 60 + 600);
    }
}

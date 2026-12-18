//! A stand-in checkout that `goatbuilder deploy` succeeds in: one goatnet
//! (`dev`), one group, one host, a signed intent, and an ansible that plays
//! clean and answers with the ledger row the play would write. No host is
//! touched.

#[path = "coverage.rs"]
mod coverage;
#[path = "signed_intent.rs"]
mod signed_intent;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

pub const HOST: &str = "dev-core-a";
pub const GROUP: &str = "dev_hosts";

/// The digest-pinned ref the standup fixture declares for portal on dev.
pub const PORTAL_REF: &str = "ghcr.io/example-org/portal:v1.4.0@sha256:3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c";

/// `ops/scripts/with-aws <profile> -- <tool> <args...>`, as goatbuilder runs
/// every ansible tool. Every call is logged to `$GB_STUB_DIR/calls`.
///
/// The inventory lists one host in `dev_hosts`. A play (`ansible-preflight.sh`)
/// is known by its file name, or by its step for admin-stores-migrate.yml: it
/// prints `fail-<name>` and exits 2 when that file is in the stub directory,
/// else it prints a clean recap. A component's ledger read answers with
/// `row-<component>` once `<component>-deploy.yml` has played, and `NO_LEDGER`
/// before.
const WITH_AWS: &str = r#"#!/bin/sh
d="${GB_STUB_DIR:?}"
printf '%s\n' "$*" >> "$d/calls"
shift
[ "$1" = "--" ] && shift
case "$1" in
  ansible-inventory)
    printf '%s\n' '{"_meta":{"hostvars":{"HOST":{}}},"all":{"children":["GROUP"]},"GROUP":{"hosts":["HOST"]}}' ;;
  ../scripts/ansible-preflight.sh)
    case "$*" in
      *admin_stores_migrate_step=*) play=$(printf '%s\n' "$*" | sed 's/.*admin_stores_migrate_step=\([a-z-]*\).*/\1/') ;;
      *) play=$(printf '%s\n' "$*" | tr ' /' '\n\n' | grep '\.yml$' | head -n 1) ;;
    esac
    if [ -f "$d/fail-$play" ]; then cat "$d/fail-$play"; exit 2; fi
    : > "$d/played-$play"
    printf 'PLAY [%s] ***\n\nPLAY RECAP ***\nHOST : ok=3 changed=1 unreachable=0 failed=0 skipped=0\n' "$play" ;;
  ansible)
    c=$(printf '%s\n' "$*" | sed 's#.*/var/lib/goat/\([a-z-]*\)/deploy-history.*#\1#')
    if [ -f "$d/played-$c-deploy.yml" ]; then
      printf '%s | CHANGED | rc=0 | (stdout) %s\n' "HOST" "$(cat "$d/row-$c")"
    else
      printf '%s | CHANGED | rc=0 | (stdout) NO_LEDGER\n' "HOST"
    fi ;;
esac
"#;

pub struct World {
    pub root: tempfile::TempDir,
    pub repo: PathBuf,
}

/// A checkout with the standup fixture's declaration, `components` (name and
/// pinned ref) on one goatnet (dev, one group, one host), the files `more`
/// (path and text), every ops/scripts entry a no-op stub except with-aws
/// (above) and served-payloads.py (the real one, which deploy's verify
/// consults), and a secrets posture that answers: no variable is needed or
/// available, so the transport phase's probe succeeds. Each component's host
/// writes a ledger row that names its pinned ref.
pub fn world(components: &[(&str, &str)], more: &[(&str, &str)]) -> World {
    let root = tempfile::tempdir().unwrap();
    let r = root.path();
    let repo = r.join("repo");
    let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let fixture = real.join("ops/goatbuilder/fixtures/standup");
    let w = |p: &str, t: &str| {
        let p = repo.join(p);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(&p, t).unwrap();
        exec(&p);
    };
    for d in ["home", "tmp", "stub", "bin"] {
        std::fs::create_dir_all(r.join(d)).unwrap();
    }
    w(
        "ops/goatbuilder/goatbuilder.yaml",
        &std::fs::read_to_string(fixture.join("goatbuilder.yaml")).unwrap(),
    );
    let declared = std::fs::read_to_string(fixture.join("declared/pins.yaml")).unwrap();
    assert!(
        declared.contains(PORTAL_REF),
        "the standup fixture no longer declares {PORTAL_REF}"
    );
    w("ops/goatbuilder/declared/pins.yaml", &declared);
    w(
        "ops/goatbuilder/converger.yaml",
        &std::fs::read_to_string(fixture.join("converger.yaml")).unwrap(),
    );
    for e in std::fs::read_dir(real.join("ops/scripts"))
        .unwrap()
        .flatten()
    {
        if e.file_type().unwrap().is_file() {
            w(
                &format!("ops/scripts/{}", e.file_name().to_string_lossy()),
                "#!/bin/sh\nexit 0\n",
            );
        }
    }
    w(
        "ops/scripts/served-payloads.py",
        &std::fs::read_to_string(real.join("ops/scripts/served-payloads.py")).unwrap(),
    );
    w(
        "ops/scripts/with-aws",
        &WITH_AWS.replace("HOST", HOST).replace("GROUP", GROUP),
    );
    // The release-ladder gate deploy runs before any host (fail-closed when it
    // is missing); with no ladder.yaml, `dev` is not a live rung and passes.
    w(
        "ops/release/ladder_gate.py",
        &std::fs::read_to_string(real.join("ops/release/ladder_gate.py")).unwrap(),
    );
    w(
        "ops/secrets/posture.py",
        "import sys\nsys.exit(0 if sys.argv[1:2] == [\"available\"] else 2)\n",
    );
    let mut table = format!("goatnets:\n  dev:\n    members: [{GROUP}]\ncomponents:\n");
    let mut pins = String::new();
    for (name, pinned) in components {
        let var = format!("{}_image", name.replace('-', "_"));
        table +=
            &format!("  {name}:\n    var: {var}\n    storage_tls: none\n    fleet: \"{pinned}\"\n");
        pins += &format!("{var}: \"{pinned}\"\n");
        w(
            &format!("ops/ansible/{name}-deploy.yml"),
            &format!("- name: {name}\n  hosts: \"{{{{ target }}}}\"\n  tasks: []\n"),
        );
        std::fs::write(r.join(format!("stub/row-{name}")), row(name, pinned)).unwrap();
    }
    w("ops/pins/fleet-pins.yaml", &table);
    w(&format!("ops/ansible/group_vars/{GROUP}/pins.yml"), &pins);
    w(
        "ops/ansible/inventory/mgmt-hosts.ini",
        &format!("[{GROUP}]\n{HOST} ansible_host=192.0.2.11\n"),
    );
    for (p, t) in more {
        w(p, t);
    }
    // Deploy's transport phase runs `netbird status`. A stand-in answers it, so
    // the test neither needs netbird on the machine nor reads a real mesh.
    let netbird = r.join("bin/netbird");
    std::fs::write(
        &netbird,
        "#!/bin/sh\necho \"netbird $*\" >> \"$GB_STUB_DIR/calls\"\nexit 0\n",
    )
    .unwrap();
    exec(&netbird);
    signed_intent::prepare(&repo, &[GROUP]);
    signed_intent::sign(&repo);
    World { root, repo }
}

fn exec(p: &Path) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755)).unwrap();
}

/// The ledger row a play writes: rollback-ledger's row cut to its component
/// and the fields deploy reads (`ts`, `action`, `ref`).
fn row(component: &str, pinned: &str) -> String {
    format!(
        r#"{{"ts": "2026-11-13T00:00:00Z", "component": "{component}", "action": "deploy", "ref": "{pinned}"}}"#
    )
}

impl World {
    /// The real binary on this checkout, with a cleared environment.
    pub fn run(&self, args: &[&str]) -> Output {
        let r = self.root.path();
        let mut path = r.join("bin").into_os_string();
        path.push(":");
        path.push(std::env::var_os("PATH").unwrap_or_default());
        Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
            .args(args)
            .arg("-C")
            .arg(&self.repo)
            .env_clear()
            .envs(coverage::profile())
            .env("PATH", path)
            .env("HOME", r.join("home"))
            .env("TMPDIR", r.join("tmp"))
            .env("GB_STUB_DIR", r.join("stub"))
            .env("GOAT_MESH_PROBE", "0")
            .env("GOAT_DOOR_OPEN", "0")
            .env("GOAT_NO_FUN", "1")
            .env("GOAT_EXPLAIN", "0")
            .env("GOAT_LANG", "en")
            .env("NO_COLOR", "1")
            .current_dir(r)
            .output()
            .unwrap()
    }

    /// Write a file the stub reads: `row-<component>` or `fail-<play>`.
    pub fn stub(&self, name: &str, text: &str) {
        std::fs::write(self.root.path().join("stub").join(name), text).unwrap();
    }

    pub fn calls(&self) -> String {
        std::fs::read_to_string(self.root.path().join("stub/calls")).unwrap_or_default()
    }
}

pub fn text(o: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

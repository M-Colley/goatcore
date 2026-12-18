//! `goatbuilder extract` past the dry run, and `goatbuilder import` of what it
//! wrote: the real binary, a stand-in checkout, plays that write the rows, and
//! an `ssh-keygen` that signs without a hardware key. No host is touched.
//!
//! extract.rs's and import.rs's own tests hold the plan, the documents and the
//! checks of each element. These hold what the operator is left with: the
//! files, signed and naming each other by digest, or a coded refusal and no
//! file at all.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{json, Value};

/// The approvers' keys: ana signs the extract, bo runs the import, dee approves.
const APPROVERS: [(&str, &str); 3] = [
    ("ana", "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIExample0000000000000000000000000000000AAAABHNzaDo="),
    ("bo", "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIExample1111111111111111111111111111111AAAABHNzaDo="),
    ("dee", "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIExample2222222222222222222222222222222AAAABHNzaDo="),
];

/// The two plays, as `with-aws` runs them: each copies its rows to the
/// directory the command names, unless `$GB_STUB_DIR/play-fails` exists.
const PLAY: &str = r#"#!/bin/sh
printf '%s\n' "$*" >> "$GB_STUB_DIR/calls"
[ ! -e "$GB_STUB_DIR/play-fails" ] || exit 4
case "$*" in
  *import-read.yml*) var=import_read_dest rows=hub ;;
  *) var=site_extract_dest rows=rows ;;
esac
dest=$(printf '%s\n' "$*" | sed -n "s/.*\"$var\":\"\([^\"]*\)\".*/\1/p")
cp "$GB_STUB_DIR/$rows"/*.json "$dest"/
"#;

/// `ssh-keygen` as extract and import call it. The signature is the namespace
/// and the file's checksum, so `-Y verify` refuses a file that changed and a
/// signature made for another purpose. `$GB_STUB_DIR/refuse-sign` holds a
/// file-name ending that is not signed.
const SSH_KEYGEN: &str = r#"#!/bin/sh
case "$1 $2" in
  "-y -f")
    [ ! -e "$GB_STUB_DIR/no-public-key" ] || exit 255
    cat "$GB_STUB_DIR/public-key" ;;
  "-Y sign")
    [ "$3 $5" = "-n -f" ] || exit 9
    for f in "$@"; do :; done
    if [ -e "$GB_STUB_DIR/refuse-sign" ]; then
      case "$f" in *"$(cat "$GB_STUB_DIR/refuse-sign")") exit 255 ;; esac
    fi
    echo "$4 $(cksum < "$f")" > "$f.sig" ;;
  "-Y verify")
    # -Y verify -f ALLOWED -I SIGNER -n NAMESPACE -s SIGNATURE
    grep -q "^$6 namespaces=\"$8\" " "$4" || exit 8
    [ "$8 $(cksum)" = "$(cat "${10}")" ] ;;
  *) exit 9 ;;
esac
"#;

struct World {
    root: tempfile::TempDir,
}

fn write(p: &Path, text: &str) {
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

fn program(p: &Path, text: &str) {
    use std::os::unix::fs::PermissionsExt;
    write(p, text);
    std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755)).unwrap();
}

/// The goatnet zagros with its hub zagros and the site zagros-b, and the rows
/// the hub's stores hold for zagros-b: two people (al is a platform admin), one
/// mesh peer, one slot and one OAuth client, and one NetBird group nothing
/// declares. `stub/hub` is what the hub answers the import: every one of them
/// still there, and the slot revoked since.
fn world() -> World {
    let root = tempfile::tempdir().unwrap();
    let r = root.path();
    let repo = r.join("repo");
    write(
        &repo.join("ops/goatbuilder/goatbuilder.yaml"),
        "schema: goatbuilder/v1\nrepo:\n  source: example-org/example-repo\n  image_namespace: ghcr.io/example-org\n  signing: intent-sign\ncomponents:\n  alpha:\n    image_workflow: alpha.yml\n    declared_in: ops/pins/fleet-pins.yaml\n    var: alpha_image\n    ledger: alpha-ledger\nenvironments:\n- name: zagros\n  converger: push-ansible\n  groups:\n  - zagros_hosts\npromotion:\n  path:\n  - name: prod\n    kind: rung\n    environment: zagros\nsecrets:\n  store: env-file\n",
    );
    let vars = repo.join("ops/ansible/group_vars");
    write(
        &vars.join("zagros_hosts/vars.yml"),
        "site_id: zagros\ngoatnet_hub_site: zagros\n",
    );
    write(
        &vars.join("zagros_b_hosts/vars.yml"),
        "site_id: zagros-b\ngoatnet_hub_site: zagros\n",
    );
    let mut listed = "goatnet_rebuild_approvers:\n".to_string();
    for (who, key) in APPROVERS {
        listed += &format!("- handle: {who}\n  ssh_key: \"{key} {who}@example.org\"\n");
        if who != "ana" {
            write(
                &r.join(format!("keys/{who}.pub")),
                &format!("{key} {who}@token\n"),
            );
        }
    }
    write(&vars.join("all/vars.yml"), &listed);
    program(
        &repo.join("ops/scripts/with-aws"),
        "#!/bin/sh\nshift 2\nexec \"$@\"\n",
    );
    program(&repo.join("ops/scripts/ansible-preflight.sh"), PLAY);
    program(&r.join("bin/ssh-keygen"), SSH_KEYGEN);
    // ana's private key handle has no .pub beside it: its public half is derived.
    write(
        &r.join("keys/ana"),
        "-----BEGIN OPENSSH PRIVATE KEY-----\nnot a key\n",
    );
    write(
        &r.join("stub/public-key"),
        &format!("{} ana@token\n", APPROVERS[0].1),
    );
    for (name, rows) in [
        (
            "kratos",
            json!([
                {"id": "a1", "email": "al@example.org", "name": "Al", "groups": ["PLATFORM-ADMIN"], "public_groups": ["PLATFORM-ADMIN"], "owner_site": "zagros_b", "created_site": "zagros_b", "created_at": "2026-01-02T00:00:00Z", "passkeys": []},
                {"id": "b2", "email": "bo@example.org", "name": "Bo", "groups": ["users"], "public_groups": ["users"], "owner_site": "zagros_b", "created_site": "zagros_b", "created_at": "2026-01-01T00:00:00Z", "passkeys": []}
            ]),
        ),
        (
            "console",
            json!([{"email": "bo@example.org", "sponsor": "ana"}]),
        ),
        (
            "netbird",
            json!({"mesh": "spock", "provenance": true, "nodes": ["zagros", "zagros_b"], "liveness": "peers", "unplaced": [], "peers": [{"id": "pb1", "name": "bo-laptop", "user_id": "b2", "key": "wgkey=", "created_at": "2026-03-01T00:00:00Z", "last_login": "2026-03-02T00:00:00Z", "last_seen": "2026-03-03T00:00:00Z", "groups": ["zagros-b-users"]}], "roles": [], "service_users": []}),
        ),
        (
            "portal",
            json!([{"slot_id": "f00", "node_class": "SENSOR", "enrolled_by": "", "assigned_at": 1767225600, "workloads": "", "leaf": {"serial": "0a", "generation": 2, "not_after": 1798761600}}]),
        ),
        (
            "hydra",
            json!([{"id": "portal-zagros-b", "scope": "openid", "redirect_uris": "[\"https://portal.example.org/cb\"]"}]),
        ),
        (
            "netbird_config",
            json!({"groups": [{"id": "g-b", "name": "zagros-b-users", "issued": "api"}, {"id": "g-x", "name": "by-hand", "issued": "api"}], "policies": [], "routes": [], "setup_keys": [], "dns_settings": [], "absent": []}),
        ),
        (
            "declared",
            json!({"acl_site": "zagros", "in_taxonomy": true, "groups": ["zagros-b-users"], "policies": [], "name_server_groups": []}),
        ),
    ] {
        write(&r.join(format!("stub/rows/{name}.json")), &rows.to_string());
    }
    for (name, rows) in [
        (
            "kratos",
            json!([{"id": "a1", "present": true, "standing": []}, {"id": "b2", "present": true, "standing": []}]),
        ),
        (
            "netbird",
            json!([{"id": "pb1", "present": true, "key": "wgkey=", "standing": []}]),
        ),
        (
            "portal",
            json!([{"id": "f00", "present": true, "serial": "0a", "revoked": true}]),
        ),
    ] {
        write(&r.join(format!("stub/hub/{name}.json")), &rows.to_string());
    }
    for d in ["home", "tmp", "out", "val"] {
        std::fs::create_dir_all(r.join(d)).unwrap();
    }
    World { root }
}

impl World {
    fn at(&self, p: &str) -> PathBuf {
        self.root.path().join(p)
    }

    fn extract(&self, out: &str) -> Output {
        let (key, out) = (self.at("keys/ana"), self.at(out));
        self.goatbuilder(&[
            "extract",
            "-C",
            self.at("repo").to_str().unwrap(),
            "zagros",
            "--site",
            "zagros-b",
            "--signer",
            "ana",
            "--mode",
            "hygiene",
            "--key",
            key.to_str().unwrap(),
            "--out",
            out.to_str().unwrap(),
        ])
    }

    /// `import` of the extract `extract` wrote, run by `who` with their own key.
    fn import(&self, who: &str, more: &[&str]) -> Output {
        self.import_with(who, who, more)
    }

    fn import_with(&self, who: &str, key: &str, more: &[&str]) -> Output {
        let (repo, key, val) = (
            self.at("repo"),
            self.at(&format!("keys/{key}")),
            self.at("val"),
        );
        let file = self.at("out").join(self.one("out", ".extract.json"));
        let mut args = vec![
            "import",
            "-C",
            repo.to_str().unwrap(),
            "zagros",
            "--site",
            "zagros-b",
            "--extract",
            file.to_str().unwrap(),
            "--signer",
            who,
            "--key",
            key.to_str().unwrap(),
        ];
        if !more.contains(&"--out") {
            args.extend(["--out", val.to_str().unwrap()]);
        }
        args.extend(more);
        self.goatbuilder(&args)
    }

    /// The one file in `dir` whose name ends so.
    fn one(&self, dir: &str, ending: &str) -> String {
        let all = names(&self.at(dir));
        let mut hits = all.iter().filter(|n| n.ends_with(ending));
        match (hits.next(), hits.next()) {
            (Some(n), None) => n.clone(),
            _ => panic!("not one {ending} in {dir}: {all:?}"),
        }
    }

    fn goatbuilder(&self, args: &[&str]) -> Output {
        let mut path = self.at("bin").into_os_string();
        path.push(":");
        path.push(std::env::var_os("PATH").unwrap_or_default());
        let mut c = Command::new(env!("CARGO_BIN_EXE_goatbuilder"));
        c.args(args)
            .env_clear()
            .envs(coverage::profile())
            .env("PATH", path)
            .env("HOME", self.at("home"))
            .env("TMPDIR", self.at("tmp"))
            .env("GB_STUB_DIR", self.at("stub"))
            .env("GOAT_MESH_PROBE", "0")
            .env("GOAT_DOOR_OPEN", "0")
            .env("GOAT_NO_FUN", "1")
            .env("GOAT_EXPLAIN", "0")
            .env("GOAT_LANG", "en")
            .env("NO_COLOR", "1")
            .current_dir(self.root.path());
        c.output().unwrap()
    }

    /// The names in the --out directory, sorted.
    fn written(&self) -> Vec<String> {
        names(&self.at("out"))
    }

    /// The run was refused with `code`, said `why`, and left no file: neither
    /// an extract nor the rows it read.
    fn refused(&self, o: &Output, code: &str, why: &str) {
        let all = text(o);
        assert!(!o.status.success(), "{all}");
        assert!(all.contains(code), "no {code} in:\n{all}");
        assert!(all.contains(why), "no \"{why}\" in:\n{all}");
        assert_eq!(self.written(), Vec::<String>::new());
        self.no_rows_left();
    }

    /// The import was refused with `code`, said `why`, and wrote no file.
    fn import_refused(&self, o: &Output, code: &str, why: &str) {
        let before = names(&self.at("val"));
        self.import_refused_leaving(o, code, why, &before);
        assert_eq!(before, Vec::<String>::new());
    }

    fn import_refused_leaving(&self, o: &Output, code: &str, why: &str, files: &[String]) {
        let all = text(o);
        assert!(!o.status.success(), "{all}");
        assert!(all.contains(code), "no {code} in:\n{all}");
        assert!(all.contains(why), "no \"{why}\" in:\n{all}");
        assert_eq!(names(&self.at("val")), files);
        self.no_rows_left();
    }

    fn no_rows_left(&self) {
        let left: Vec<String> = names(&self.at("tmp"))
            .into_iter()
            .filter(|n| n.starts_with("goatbuilder-extract-"))
            .collect();
        assert_eq!(left, Vec::<String>::new());
    }
}

fn names(dir: &Path) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    v.sort();
    v
}

fn sha256(bytes: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn json_at(p: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap()
}

fn text(o: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

#[test]
fn an_extract_leaves_two_signed_files_the_second_naming_the_first_by_digest() {
    let w = world();
    let o = w.extract("out");
    assert!(o.status.success(), "{}", text(&o));
    let files = w.written();
    let ends: Vec<&str> = files
        .iter()
        .map(|f| f.split_once('.').map_or("", |(_, e)| e))
        .collect();
    assert_eq!(
        ends,
        [
            "drift.json",
            "drift.json.sig",
            "extract.json",
            "extract.json.sig"
        ],
        "{files:?}"
    );
    let read = |i: usize| std::fs::read(w.at("out").join(&files[i])).unwrap();
    let (drift, extract): (Value, Value) = (
        serde_json::from_slice(&read(0)).unwrap(),
        serde_json::from_slice(&read(2)).unwrap(),
    );
    assert_eq!(extract["schema"], "goat-site-extract/v1");
    assert_eq!(extract["site"], "zagros-b");
    assert_eq!(extract["source"], "hub");
    assert_eq!(extract["people"].as_array().unwrap().len(), 2);
    assert_eq!(drift["extract"], json!(files[2]));
    assert_eq!(drift["extract_sha256"], json!(sha256(&read(2))));
    assert_eq!(drift["drift_count"], 1, "{drift}");

    let said = text(&o);
    assert!(said.contains(&files[2]), "{said}");
    assert!(said.contains("2 people"), "{said}");
    assert!(
        said.contains("1 setting(s) the configuration does not declare"),
        "{said}"
    );
    let calls = std::fs::read_to_string(w.at("stub/calls")).unwrap();
    assert!(
        calls.contains("site-extract.yml --limit zagros_hosts"),
        "{calls}"
    );
    w.no_rows_left();
}

#[test]
fn a_play_that_fails_leaves_no_file_and_says_where_it_failed() {
    let w = world();
    write(&w.at("stub/play-fails"), "");
    let o = w.extract("out");
    w.refused(&o, "extract", "site-extract.yml exited 4 at zagros_hosts");
}

#[test]
fn a_store_the_play_did_not_write_or_wrote_badly_is_refused() {
    let w = world();
    std::fs::remove_file(w.at("stub/rows/hydra.json")).unwrap();
    w.refused(&w.extract("out"), "GB-652", "site-extract.yml wrote no");
    write(&w.at("stub/rows/hydra.json"), "fatal: no such container");
    w.refused(&w.extract("out"), "GB-652", "hydra.json is not JSON");
}

#[test]
fn neither_file_is_left_when_one_of_them_is_not_signed() {
    for ending in [".extract.json", ".drift.json"] {
        let w = world();
        write(&w.at("stub/refuse-sign"), ending);
        w.refused(&w.extract("out"), "GB-652", "ssh-keygen -Y sign exited 255");
    }
}

#[test]
fn an_out_directory_that_is_not_there_is_refused() {
    let w = world();
    w.refused(&w.extract("absent"), "GB-652", "could not write");
}

#[test]
fn a_key_no_public_half_can_be_read_from_is_refused_before_the_read() {
    let w = world();
    write(&w.at("stub/no-public-key"), "");
    w.refused(&w.extract("out"), "GB-652", "not a public key");
    assert!(!w.at("stub/calls").exists(), "the play ran");
}

/// The world after ana's extract.
fn extracted() -> World {
    let w = world();
    let o = w.extract("out");
    assert!(o.status.success(), "{}", text(&o));
    w
}

/// The world after bo's import too, with the review page it wrote.
fn imported() -> (World, PathBuf) {
    let w = extracted();
    let o = w.import("bo", &[]);
    assert!(o.status.success(), "{}", text(&o));
    let page = w.at("val").join(w.one("val", ".review.json"));
    (w, page)
}

/// The result of `check` for the element `id` of a validation record.
fn result<'a>(record: &'a Value, id: &str, check: &str) -> &'a str {
    let find = |list: &'a Value, key: &str, want: &str| {
        list.as_array()
            .unwrap()
            .iter()
            .find(|e| e[key] == want)
            .unwrap_or_else(|| panic!("no {want} in {list}"))
    };
    let element = find(&record["elements"], "id", id);
    find(&element["checks"], "name", check)["result"]
        .as_str()
        .unwrap()
}

#[test]
fn an_import_leaves_a_signed_record_of_the_hubs_answers_and_a_review_page() {
    let (w, page_path) = imported();
    assert_eq!(names(&w.at("val")).len(), 3, "{:?}", names(&w.at("val")));
    w.one("val", ".validation.json.sig");
    let vname = w.one("val", ".validation.json");
    let record = json_at(&w.at("val").join(&vname));
    let extract = w.at("out").join(w.one("out", ".extract.json"));
    assert_eq!(record["signer"], "bo");
    assert_eq!(record["extract_signer"], "ana");
    assert_eq!(
        record["extract_sha256"],
        json!(sha256(&std::fs::read(extract).unwrap()))
    );
    assert_eq!(record["drift_count"], 1);
    for id in ["a1", "b2", "pb1", "f00"] {
        assert_eq!(result(&record, id, "still_enrolled"), "pass", "{id}");
    }
    assert_eq!(result(&record, "pb1", "not_revoked"), "pass");
    assert_eq!(result(&record, "f00", "not_revoked"), "fail");

    let page = json_at(&page_path);
    assert_eq!(page["validation"], json!(vname));
    assert_eq!(
        page["validation_sha256"],
        json!(sha256(&std::fs::read(w.at("val").join(&vname)).unwrap()))
    );
    let privileged: Vec<&Value> = page["privileged"].as_array().unwrap().iter().collect();
    assert!(
        privileged.iter().any(|e| e["id"] == "a1"),
        "al is a platform admin: {page}"
    );
    assert!(!privileged.iter().any(|e| e["id"] == "b2"), "{page}");

    let calls = std::fs::read_to_string(w.at("stub/calls")).unwrap();
    let read = calls.lines().last().unwrap();
    assert!(
        read.contains("import-read.yml --limit zagros_hosts"),
        "{read}"
    );
    for ids in [
        r#""import_read_people":["a1","b2"]"#,
        r#""import_read_peers":["pb1"]"#,
        r#""import_read_slots":["f00"]"#,
    ] {
        assert!(read.contains(ids), "no {ids} in {read}");
    }
    w.no_rows_left();
}

#[test]
fn an_offline_import_reads_no_hub_and_records_its_checks_not_run() {
    let w = extracted();
    let o = w.import("bo", &["--offline"]);
    assert!(o.status.success(), "{}", text(&o));
    let record = json_at(&w.at("val").join(w.one("val", ".validation.json")));
    for check in ["still_enrolled", "not_revoked"] {
        assert_eq!(result(&record, "b2", check), "not_run");
    }
    let calls = std::fs::read_to_string(w.at("stub/calls")).unwrap();
    assert!(!calls.contains("import-read.yml"), "{calls}");
}

#[test]
fn a_dry_run_combs_and_writes_nothing_and_the_extracts_signer_is_told_what_they_may_not_do() {
    let w = extracted();
    let o = w.import("ana", &["--dry-run"]);
    let said = text(&o);
    assert!(o.status.success(), "{said}");
    assert!(said.contains("no validation record was written"), "{said}");
    assert!(said.contains("never approve its elements"), "{said}");
    assert_eq!(names(&w.at("val")), Vec::<String>::new());
}

#[test]
fn an_import_by_someone_unlisted_or_with_another_key_is_refused_before_the_read() {
    let w = extracted();
    let o = w.import_with("cy", "bo", &[]);
    w.import_refused(&o, "GB-675", "not on goatnet_rebuild_approvers");
    let o = w.import_with("bo", "dee", &[]);
    w.import_refused(&o, "GB-675", "is not the FIDO2 key");
    let calls = std::fs::read_to_string(w.at("stub/calls")).unwrap();
    assert!(!calls.contains("import-read.yml"), "{calls}");
}

#[test]
fn a_hub_that_is_not_named_or_is_no_inventory_group_is_refused() {
    let w = extracted();
    let vars = w.at("repo/ops/ansible/group_vars/zagros_b_hosts/vars.yml");
    write(&vars, "site_id: zagros-b\n");
    w.import_refused(&w.import("bo", &[]), "GB-675", "names no hub");
    write(&vars, "site_id: zagros-b\ngoatnet_hub_site: absent\n");
    w.import_refused(
        &w.import("bo", &[]),
        "GB-675",
        "no inventory group <site_id>_hosts is the hub absent",
    );
}

#[test]
fn a_hub_read_that_fails_or_is_incomplete_is_refused() {
    let w = extracted();
    write(&w.at("stub/play-fails"), "");
    w.import_refused(
        &w.import("bo", &[]),
        "GB-675",
        "import-read.yml exited 4 at zagros_hosts",
    );
    std::fs::remove_file(w.at("stub/play-fails")).unwrap();
    write(&w.at("stub/hub/portal.json"), "fatal: no such container");
    w.import_refused(&w.import("bo", &[]), "GB-675", "portal.json is not JSON");
    std::fs::remove_file(w.at("stub/hub/portal.json")).unwrap();
    w.import_refused(&w.import("bo", &[]), "GB-675", "import-read.yml wrote no");
}

#[test]
fn a_record_that_cannot_be_written_or_signed_leaves_no_file() {
    let w = extracted();
    let absent = w.at("absent");
    let o = w.import("bo", &["--out", absent.to_str().unwrap()]);
    w.import_refused(&o, "GB-675", "could not write");
    write(&w.at("stub/refuse-sign"), ".validation.json");
    w.import_refused(
        &w.import("bo", &[]),
        "GB-652",
        "ssh-keygen -Y sign exited 255",
    );
}

#[test]
fn an_approval_names_the_page_and_what_was_struck_and_is_made_once() {
    let (w, page) = imported();
    let strike = json_at(&page)["privileged"][0]["id"]
        .as_str()
        .unwrap()
        .to_string();
    let args = ["--approve", page.to_str().unwrap(), "--strike", &strike];
    let o = w.import("dee", &args);
    assert!(o.status.success(), "{}", text(&o));
    let approval = json_at(&w.at("val").join(w.one("val", ".approval.json")));
    w.one("val", ".approval.json.sig");
    assert_eq!(approval["approver"], "dee");
    assert_eq!(approval["struck"], json!([strike]));
    assert!(!approval["approved"]
        .as_array()
        .unwrap()
        .contains(&json!(strike)));
    assert_eq!(
        approval["review_sha256"],
        json!(sha256(&std::fs::read(&page).unwrap()))
    );
    let files = names(&w.at("val"));
    let o = w.import("dee", &args);
    w.import_refused_leaving(&o, "GB-681", "this page is approved already", &files);
}

#[test]
fn an_approval_by_the_extracts_signer_of_an_unknown_element_or_unsigned_is_refused() {
    let (w, page) = imported();
    let files = names(&w.at("val"));
    let page = page.to_str().unwrap();
    let o = w.import("ana", &["--approve", page]);
    w.import_refused_leaving(&o, "GB-681", "no one approves their own extract", &files);
    let o = w.import("dee", &["--approve", page, "--strike", "zz"]);
    w.import_refused_leaving(&o, "GB-681", "--strike zz", &files);
    write(&w.at("stub/refuse-sign"), ".approval.json");
    let o = w.import("dee", &["--approve", page]);
    w.import_refused_leaving(&o, "GB-652", "ssh-keygen -Y sign exited 255", &files);
}

#[test]
fn a_page_that_is_not_the_one_import_wrote_is_refused() {
    let (w, page) = imported();
    let files = names(&w.at("val"));
    let wrote = std::fs::read_to_string(&page).unwrap();
    let absent = w.at("val/absent.json");
    let o = w.import("dee", &["--approve", absent.to_str().unwrap()]);
    w.import_refused_leaving(&o, "GB-681", "cannot read the review page", &files);
    // One field of the page changed, the page still canonical.
    let with = |key: &str, value: Value| {
        let mut p: Value = serde_json::from_str(&wrote).unwrap();
        p[key] = value;
        p.to_string()
    };
    for (text, why) in [
        ("{not json".to_string(), "is not JSON"),
        (format!("{wrote}\n"), "is not in canonical form"),
        (
            with("site", json!("zagros-c")),
            "page of goatnet zagros site zagros-b",
        ),
        (
            with("extract_sha256", json!("00")),
            "the page names extract sha256",
        ),
        (
            with("validation", json!("../x.json")),
            "names no validation record beside it",
        ),
        (
            with("validation", json!("x.json")),
            "cannot read the validation record",
        ),
        (with("validation_sha256", json!("00")), "and the page names"),
        (with("privileged", json!([])), "it was edited"),
    ] {
        std::fs::write(&page, text).unwrap();
        let o = w.import("dee", &["--approve", page.to_str().unwrap()]);
        w.import_refused_leaving(&o, "GB-681", why, &files);
    }
}

#[test]
fn a_page_whose_validation_record_is_not_signed_is_refused() {
    let (w, page) = imported();
    let files = names(&w.at("val"));
    write(
        &w.at("val").join(w.one("val", ".validation.json.sig")),
        "goat-site-extract 0 0\n",
    );
    let o = w.import("dee", &["--approve", page.to_str().unwrap()]);
    w.import_refused_leaving(&o, "GB-681", "does not verify as signed by bo", &files);
}

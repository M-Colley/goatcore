//! `goatbuilder labels` (ADR 1282 §7), run as the built binary: the sheet of
//! the shipped example site, the default inventory of a checkout, and the two
//! refusals, each of which writes nothing.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn example() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/bootstrap/examples/zagros-host-site.ini")
}

fn labels(root: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["labels", "-C", root.to_str().unwrap()])
        .args(args)
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("HOME", root.join("home"))
        .output()
        .unwrap()
}

fn said(o: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

fn written(dir: &Path) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    v.sort();
    v
}

#[test]
fn the_example_site_gets_a_letter_and_an_a4_sheet() {
    let t = tempfile::tempdir().unwrap();
    let out = t.path().join("out");
    std::fs::create_dir(&out).unwrap();
    let o = labels(
        t.path(),
        &[
            "zagros_site",
            "--inventory",
            example().to_str().unwrap(),
            "--out",
            out.to_str().unwrap(),
        ],
    );
    assert_eq!(o.status.code(), Some(0), "{}", said(&o));
    assert!(
        said(&o).contains("8 machine(s) of zagros_site named by ADR 1282; 8 with a blank MAC line"),
        "{}",
        said(&o)
    );
    assert_eq!(
        written(&out),
        [
            "labels-zagros_site-a4.html",
            "labels-zagros_site-letter.html"
        ]
    );
    let a4 = std::fs::read_to_string(out.join("labels-zagros_site-a4.html")).unwrap();
    let letter = std::fs::read_to_string(out.join("labels-zagros_site-letter.html")).unwrap();
    assert!(a4.contains("size: A4;") && letter.contains("size: letter;"));
    assert_eq!(
        a4.matches("class=\"label\"").count(),
        24,
        "front, top and box for each of 8 machines"
    );
    for want in [
        "core-a-lab-north-karbon",
        "case port 1 (enp5s0) MAC:",
        "the one wired port MAC:",
        "jump-01-lab-north-thor",
        "host name today: <b>zagros-jump</b>",
        "rung lab &middot; site north &middot; north hall, rack 2",
        "management plane (mesh control, identity, fabric router)",
    ] {
        assert!(a4.contains(want), "{want} not on the sheet");
    }
}

#[test]
fn one_paper_writes_one_file() {
    let t = tempfile::tempdir().unwrap();
    let o = labels(
        t.path(),
        &[
            "zagros_hosts",
            "--inventory",
            example().to_str().unwrap(),
            "--paper",
            "letter",
            "--out",
            t.path().to_str().unwrap(),
        ],
    );
    assert_eq!(o.status.code(), Some(0), "{}", said(&o));
    assert_eq!(
        written(t.path())
            .iter()
            .filter(|f| f.ends_with(".html"))
            .collect::<Vec<_>>(),
        ["labels-zagros_hosts-letter.html"]
    );
}

#[test]
fn the_checkout_inventory_and_its_group_vars_are_the_default() {
    let t = tempfile::tempdir().unwrap();
    let ansible = t.path().join("ops/ansible");
    std::fs::create_dir_all(ansible.join("inventory")).unwrap();
    std::fs::create_dir_all(ansible.join("group_vars")).unwrap();
    std::fs::write(
        ansible.join("inventory/mgmt-hosts.ini"),
        "[zagros_relay_hosts]\nrelay-01-dev-north-vm goat_model=ec2\n",
    )
    .unwrap();
    std::fs::write(
        ansible.join("group_vars/zagros_relay_hosts.yml"),
        "site_id: zagros\nsite_name_code: north\ngoatnet_rung: dev\nsite_location: cloud\n",
    )
    .unwrap();
    let o = labels(
        t.path(),
        &[
            "zagros_relay_hosts",
            "--paper",
            "a4",
            "--out",
            t.path().to_str().unwrap(),
        ],
    );
    assert_eq!(o.status.code(), Some(0), "{}", said(&o));
    assert!(t.path().join("labels-zagros_relay_hosts-a4.html").is_file());
}

#[test]
fn a_refused_name_writes_nothing() {
    let t = tempfile::tempdir().unwrap();
    let inv = t.path().join("hosts.ini");
    std::fs::write(&inv, "[s]\nzagros-core-a router_role=A goat_model=karbon-801\n[s:vars]\nsite_id=north\ngoatnet_rung=prod\nsite_location=x\n").unwrap();
    let out = t.path().join("out");
    std::fs::create_dir(&out).unwrap();
    let o = labels(
        t.path(),
        &[
            "s",
            "--inventory",
            inv.to_str().unwrap(),
            "--out",
            out.to_str().unwrap(),
        ],
    );
    assert_eq!(o.status.code(), Some(2), "{}", said(&o));
    assert!(
        said(&o).contains("GB-473")
            && said(&o).contains("zagros-core-a: is not <role>-<a|b|nn>-<env>-<site>-<hw>"),
        "{}",
        said(&o)
    );
    assert!(written(&out).is_empty());
}

#[test]
fn a_label_that_cannot_be_filled_writes_nothing() {
    let t = tempfile::tempdir().unwrap();
    let inv = t.path().join("hosts.ini");
    std::fs::write(&inv, "[s]\ncore-a-prod-north-karbon router_role=A\n[s:vars]\nsite_id=north\ngoatnet_rung=prod\nsite_location=x\n").unwrap();
    let out = t.path().join("out");
    std::fs::create_dir(&out).unwrap();
    let o = labels(
        t.path(),
        &[
            "s",
            "--inventory",
            inv.to_str().unwrap(),
            "--out",
            out.to_str().unwrap(),
        ],
    );
    assert_eq!(o.status.code(), Some(2), "{}", said(&o));
    assert!(
        said(&o).contains("GB-474")
            && said(&o).contains(
                "declare goat_model, one of the karbon platforms: karbon-801, karbon-802"
            ),
        "{}",
        said(&o)
    );
    assert!(written(&out).is_empty());
}

#[test]
fn a_missing_inventory_is_named() {
    let t = tempfile::tempdir().unwrap();
    let o = labels(t.path(), &["s", "--out", t.path().to_str().unwrap()]);
    assert_eq!(o.status.code(), Some(2), "{}", said(&o));
    assert!(
        said(&o).contains("GB-254") && said(&o).contains("ops/ansible/inventory/mgmt-hosts.ini"),
        "{}",
        said(&o)
    );
}

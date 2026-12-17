"""Tests for files/pkg-minimize-plan.py: the decision, its hash and every refusal."""
import importlib.util
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("plan", HERE.parent / "files" / "pkg-minimize-plan.py")
plan_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan_mod)

SPEC = {"keep": ["openssh-server", "curl", "linux-image-6.8.0-1-generic"],
        "candidates": {"conveniences": ["byobu", "tmux", "nano"], "radios": ["bluez"]}}


def pkgs(*names):
    return {n: {"name": n.split(":")[0], "version": "1.0"} for n in names}


def sim(lines, rc=0, err="", auto=(), before=()):
    """apt-get -s: `lines` for the purge; the purge with --auto-remove adds `auto`;
    autoremove alone takes `before`."""
    def f(argv, mode="purge"):
        out = {"purge": list(lines), "purge-auto": list(lines) + list(auto),
               "autoremove": list(before)}[mode]
        return subprocess.CompletedProcess(argv, rc, stdout="\n".join(out), stderr=err)
    return f


def test_clean_purge_names_only_its_groups():
    installed = pkgs("openssh-server", "curl", "byobu", "tmux", "vim-tiny")
    out = plan_mod.plan(SPEC, installed, {"curl"},
                        sim(["Purg byobu [5.1]", "Purg tmux [3.4]", "Conf x"]))
    assert out["refusals"] == []
    assert [p["package"] for p in out["decision"]["purge"]] == ["byobu", "tmux"]
    assert out["decision"]["mark_manual"] == []  # the purge orphans nothing
    assert out["decision"]["pin_never_install"] == ["byobu", "tmux"]
    assert out["decision"]["unpin"] == []
    assert out["decision"]["install_recommends"] is False


def test_uninstalled_candidates_are_skipped_and_nothing_to_do_is_not_a_refusal():
    out = plan_mod.plan(SPEC, pkgs("openssh-server"), set(), sim([]))
    assert out["refusals"] == [] and out["decision"]["purge"] == []


def test_refuses_an_unnamed_removal():
    out = plan_mod.plan(SPEC, pkgs("byobu", "ubuntu-server"), set(),
                        sim(["Purg byobu [5.1]", "Purg ubuntu-server [1.539]"]))
    assert any("no purge group names: ubuntu-server" in r for r in out["refusals"])


def test_refuses_taking_a_keep_package():
    out = plan_mod.plan(SPEC, pkgs("bluez", "curl"), set(),
                        sim(["Purg bluez [5]", "Remv curl [8]"]))
    assert any("keep-list packages: curl" in r for r in out["refusals"])


def test_refuses_an_install():
    out = plan_mod.plan(SPEC, pkgs("nano"), set(), sim(["Purg nano [7]", "Inst vim [9]"]))
    assert any("install or upgrade: vim" in r for r in out["refusals"])


def test_refuses_a_package_on_both_lists():
    spec = {"keep": ["tmux"], "candidates": {"c": ["tmux"]}}
    out = plan_mod.plan(spec, pkgs("tmux"), set(), sim([]))
    assert any("keep list and in a purge group: tmux" in r for r in out["refusals"])
    assert out["decision"]["purge"] == []


def test_refuses_when_apt_cannot_plan():
    out = plan_mod.plan(SPEC, pkgs("nano"), set(), sim([], rc=100, err="E: broken"))
    assert any("cannot plan the purge: E: broken" in r for r in out["refusals"])


def test_hash_follows_the_decision_only():
    a = plan_mod.plan(SPEC, pkgs("tmux"), set(), sim(["Purg tmux [3]"]))
    b = plan_mod.plan(SPEC, pkgs("tmux", "vim-tiny"), set(), sim(["Purg tmux [3]"]))
    assert a["sha256"] == b["sha256"]  # an unrelated package does not change the decision
    c = plan_mod.plan(SPEC, pkgs("tmux", "vim-tiny"), set(),
                      sim(["Purg tmux [3]"], auto=["Remv vim-tiny [9]"]))
    assert c["sha256"] != a["sha256"]  # a package the purge orphans is a new decision
    newer = pkgs("tmux")
    newer["tmux"]["version"] = "1.1"
    c = plan_mod.plan(SPEC, newer, set(), sim(["Purg tmux [3]"]))
    assert c["sha256"] != a["sha256"]  # a different version is a different decision


def test_globs_and_foreign_architecture():
    spec = {"keep": [], "candidates": {"leftovers": ["python2.7*"]}}
    out = plan_mod.plan(spec, pkgs("python2.7-minimal:armhf", "python3"), set(),
                        sim(["Purg python2.7-minimal:armhf [2.7]"]))
    assert out["refusals"] == []
    assert out["decision"]["purge"][0]["package"] == "python2.7-minimal:armhf"


def test_parse_simulation():
    taken, installs = plan_mod.parse_simulation(
        "Reading...\nPurg a [1]\nRemv b:amd64 [2]\nInst c (3)\nConf c (3)\n")
    assert taken == {"a", "b"} and installs == {"c"}


def test_what_a_purged_meta_pulled_in_is_marked_manual_and_old_kernels_are_not():
    # ubuntu-server is purged; lvm2, which only it held, is orphaned and marked manual, so
    # a later apt autoremove cannot take it unreviewed. The old kernel autoremove takes
    # already is not marked, so it stays removable and /boot does not fill.
    spec = {"keep": [], "candidates": {"dependants": ["ubuntu-server"]}}
    installed = pkgs("ubuntu-server", "lvm2", "openssh-server",
                     "linux-image-6.8.0-40-generic", "linux-modules-6.8.0-40-generic")
    old = ["Remv linux-image-6.8.0-40-generic [6.8.0-40.40]",
           "Remv linux-modules-6.8.0-40-generic [6.8.0-40.40]"]
    out = plan_mod.plan(spec, installed, {"openssh-server"},
                        sim(["Purg ubuntu-server [1.539]"], auto=["Remv lvm2 [2.03]"] + old,
                            before=old))
    assert out["refusals"] == []
    assert out["decision"]["mark_manual"] == ["lvm2"]
    assert out["simulation"]["orphaned"] == ["lvm2"]


def test_a_keep_package_autoremove_would_take_is_marked_but_not_an_old_kernel():
    spec = {"keep": ["curl", "linux-modules-extra-*"], "candidates": {"c": ["nano"]}}
    installed = pkgs("nano", "curl", "linux-modules-extra-6.8.0-40-generic",
                     "linux-modules-extra-6.8.0-45-generic")
    before = ["Remv curl [8]", "Remv linux-modules-extra-6.8.0-40-generic [6.8.0-40.40]",
              "Remv linux-modules-extra-6.8.0-45-generic [6.8.0-45.45]"]
    out = plan_mod.plan(spec, installed, set(), sim(["Purg nano [7]"], auto=before, before=before),
                        running="6.8.0-45-generic")
    assert out["refusals"] == []
    # curl and the running kernel's modules are kept from autoremove; the old kernel's are not
    assert out["decision"]["mark_manual"] == ["curl", "linux-modules-extra-6.8.0-45-generic"]


def test_other_kernel():
    assert plan_mod.other_kernel("linux-image-6.8.0-40-generic", "6.8.0-45-generic")
    assert plan_mod.other_kernel("linux-raspi-tools-6.8.0-1010", "6.8.0-1012-raspi")
    assert not plan_mod.other_kernel("linux-image-6.8.0-45-generic", "6.8.0-45-generic")
    assert not plan_mod.other_kernel("linux-generic", "6.8.0-45-generic")
    # the whole version and ABI is compared: 6.8.0-45 is not running under 6.8.0-450
    assert plan_mod.other_kernel("linux-image-6.8.0-45-generic", "6.8.0-450-generic")
    assert not plan_mod.other_kernel("linux-image-6.8.0-450-generic", "6.8.0-450-generic")
    assert plan_mod.other_kernel("linux-image-6.8.0-4-generic", "6.8.0-40-generic")
    # only linux-* packages are kernel packages
    assert not plan_mod.other_kernel("libfoo-1.2.3-4", "6.8.0-45-generic")


def test_refuses_when_apt_cannot_plan_the_autoremove():
    def f(argv, mode="purge"):
        rc = 100 if mode == "autoremove" else 0
        return subprocess.CompletedProcess(argv, rc, stdout="Purg nano [7]", stderr="E: held")
    out = plan_mod.plan(SPEC, pkgs("nano"), set(), f)
    assert any("cannot plan the autoremove: E: held" in r for r in out["refusals"])
    # with nothing to purge, the keep list's marking still needs the autoremove: refuse too
    out = plan_mod.plan(SPEC, pkgs("vim-tiny"), set(), f)
    assert any("cannot plan the autoremove: E: held" in r for r in out["refusals"])


def test_earlier_pins_stay_and_a_pin_now_kept_is_dropped():
    pinned = {"nano", "tmux", "byobu"}
    spec = dict(SPEC, keep=SPEC["keep"] + ["tmux"], candidates={"radios": ["bluez"]})
    out = plan_mod.plan(spec, pkgs("bluez", "curl"), set(), sim(["Purg bluez [5]"]), pinned)
    assert out["refusals"] == []
    assert out["decision"]["unpin"] == ["tmux"]
    assert out["decision"]["pin_never_install"] == ["bluez", "byobu", "nano"]


def test_a_dropped_pin_changes_the_hash():
    a = plan_mod.plan(SPEC, pkgs("curl"), set(), sim([]), {"tmux"})
    spec = dict(SPEC, keep=SPEC["keep"] + ["tmux"])
    b = plan_mod.plan(spec, pkgs("curl"), set(), sim([]), {"tmux"})
    assert a["decision"]["pin_never_install"] == ["tmux"] and b["decision"]["unpin"] == ["tmux"]
    assert a["sha256"] != b["sha256"]


def test_pinned_packages_reads_the_role_pin_file(tmp_path):
    f = tmp_path / "goat-pkg-minimize.pref"
    f.write_text("# Managed by goat\nPackage: byobu tmux\nPin: release *\nPin-Priority: -1\n")
    assert plan_mod.pinned_packages(str(f)) == {"byobu", "tmux"}
    assert plan_mod.pinned_packages(str(tmp_path / "absent")) == set()

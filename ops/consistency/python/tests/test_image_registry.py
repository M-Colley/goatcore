#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_image_registry.py — a goatnet whose row names `image_registry:` resolves
# every image pin under that registry, same name and digest (ADR 1350,
# resolve.apply_image_registry; goatbuilder's pins_table.rs holds the same rules,
# and ops/goatbuilder/parity-pins-image-registry.sh holds the two avenues equal).
#
# Runs under pytest (CI) and as a plain script (exit 0 = all pass).

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..")))

from goat_consistency import SchemaError, resolve  # noqa: E402

D = "@sha256:" + "0" * 64
REG = "registry.example.internal:5443/goat"


UNSET = object()


def table(registry=UNSET):
    goatnets = {"g": {"members": ["m"]}, "h": {"members": ["n"]}}
    if registry is not UNSET:
        goatnets["g"]["image_registry"] = registry
    comps = {"goat": {"var": "goat_image", "fleet": "ghcr.io/example/goat" + D,
                      "deviations": {"m": {"value": "ghcr.io/example/goat" + D.replace("0", "1"), "reason": "r"}}},
             "hub": {"var": "hub_image", "fleet": "redis" + D},
             "conf": {"var": "conf_sha", "artifact_type": "config", "fleet": "conf" + D}}
    return goatnets, comps


def test_served_from_qualifies_and_keeps_the_digest():
    assert resolve.served_from("ghcr.io/o/x" + D, REG) == REG + "/ghcr.io/o/x" + D
    assert resolve.served_from("redis" + D, REG) == REG + "/docker.io/library/redis" + D
    assert resolve.served_from("example/proxy" + D, REG) == REG + "/docker.io/example/proxy" + D


def test_only_the_naming_goatnet_moves_and_only_images():
    goatnets, comps = table(REG)
    resolve.apply_image_registry(goatnets, comps)
    assert resolve.resolve(comps["hub"], "m", "g")[0] == REG + "/docker.io/library/redis" + D
    value, dev = resolve.resolve(comps["goat"], "m", "g")
    assert value == REG + "/ghcr.io/example/goat" + D.replace("0", "1") and dev["reason"] == "r"
    assert resolve.resolve(comps["hub"], "n", "h") == ("redis" + D, None)
    assert resolve.resolve(comps["conf"], "m", "g") == ("conf" + D, None)


def test_unset_moves_nothing_and_is_idempotent():
    goatnets, comps = table()
    resolve.apply_image_registry(goatnets, comps)
    resolve.apply_image_registry(goatnets, comps)
    assert resolve.REGISTRY_KEY not in comps["hub"]
    assert resolve.resolve(comps["hub"], "m", "g") == ("redis" + D, None)


def test_loopback_is_localhost_or_an_address_in_127_0_0_0_8():
    for reg in ("127.0.0.1:5000/goat", "127.1.2.254:5000/goat", "localhost:5000/goat"):
        assert resolve.registry_is_loopback(reg), reg
    for reg in (REG, "127.example.internal:5443/goat", "127.0.0.256:5443/goat",
                "127.0.0:5443/goat", "localhost.example.internal:5443/goat"):
        assert not resolve.registry_is_loopback(reg), reg
    assert resolve.registry_host(REG) == "registry.example.internal:5443"


def refused(reg):
    goatnets, comps = table(reg)
    try:
        resolve.apply_image_registry(goatnets, comps)
    except SchemaError as e:
        return str(e)
    raise AssertionError("accepted %r" % (reg,))


def test_a_malformed_registry_is_refused():
    for bad in ("https://r.example.internal/goat", "r.example.internal", 5, None,
                REG + "\n", "\n" + REG):
        assert "must be <host>:<port>/<namespace>" in refused(bad), bad


def test_a_registry_that_is_not_loopback_names_its_port():
    for bad in ("registry/goat", "registry.example.internal/goat", "127.example.internal/goat"):
        assert "names no port" in refused(bad), bad
    for reg in ("localhost/goat", "127.0.0.1/goat", REG):
        assert resolve.image_registry_problem(reg) is None, reg


def test_a_port_outside_1_65535_is_refused():
    assert "outside 1-65535" in refused("registry.example.internal:99999/goat")
    assert "outside 1-65535" in refused("registry.example.internal:0/goat")
    assert resolve.image_registry_problem("registry.example.internal:65535/goat") is None


class Tree:
    """A scratch ops/ansible the member checks read, in place of the repo's."""

    def __init__(self, files):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.ans = os.path.join(self.tmp.name, "ops", "ansible")
        for path, text in files.items():
            full = os.path.join(self.ans, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(text)
        self.saved = (resolve.GROUP_VARS, resolve.INVENTORY_DIR, resolve.HOST_VARS_DIR)

    def __enter__(self):
        resolve.GROUP_VARS = os.path.join(self.ans, "group_vars")
        resolve.INVENTORY_DIR = os.path.join(self.ans, "inventory")
        resolve.HOST_VARS_DIR = os.path.join(self.ans, "host_vars")
        return self

    def __exit__(self, *exc):
        resolve.GROUP_VARS, resolve.INVENTORY_DIR, resolve.HOST_VARS_DIR = self.saved
        self.tmp.cleanup()

    def settings(self, member="m", goatnet_members=("m",)):
        return [(os.path.basename(w) if os.sep in w else w, v)
                for w, v in resolve.registry_settings(member, goatnet_members)]


def test_the_member_settings_read_every_vars_file_ansible_loads_after_pins():
    files = {
        "group_vars/m/pins.yml": "docker_engine_image_registry: rendered\n",
        "group_vars/m/site.yml": "docker_engine_image_registry: a\n",
        "group_vars/m/zz.yaml": "docker_engine_image_registry: b\n",
        "group_vars/m/nested/later": "docker_engine_image_registry: c\n",
        "group_vars/m/notes.txt": "docker_engine_image_registry: never\n",
        "inventory/site.ini": "[m:children]\nm_core\n[m_core]\nh1 x=1 docker_engine_image_registry='d'\n[m:vars]\ndocker_engine_image_registry=never\n",
        "group_vars/m_core/x.yml": "docker_engine_image_registry: g\n",
        "group_vars/unrelated/x.yml": "docker_engine_image_registry: never\n",
        "host_vars/h1.yml": "docker_engine_image_registry: e\n",
        "inventory/host_vars/h1/registry.yml": "docker_engine_image_registry: f\n",
        "host_vars/other.yml": "docker_engine_image_registry: never\n",
    }
    with Tree(files) as t:
        assert t.settings() == [("later", "c"), ("site.yml", "a"), ("zz.yaml", "b"), ("x.yml", "g"),
                                ("the inventory line of host 'h1'", "d"),
                                ("h1.yml", "e"), ("registry.yml", "f")]


def test_a_vault_encrypted_or_absent_vars_file_names_no_registry():
    files = {"group_vars/m/vault.yml": "$ANSIBLE_VAULT;1.1;AES256\n6162\n"}
    with Tree(files) as t:
        assert t.settings() == []
        assert t.settings("nobody") == []


def registry_check(reg, files):
    goatnets, comps = table(reg)
    goatnets["g"]["members"] = ["m"]
    files = dict(files)
    for v in resolve.REGISTRY_TRUST_VARS:
        files.setdefault("group_vars/m/trust.yml", "")
        files["group_vars/m/trust.yml"] += "%s: files/x\n" % v
    with Tree(files):
        resolve.apply_image_registry(goatnets, comps)
        try:
            resolve.check_image_registry(goatnets, comps)
        except SchemaError as e:
            return str(e)
    return None


def test_a_registry_setting_that_is_not_text_is_refused_as_the_role_cannot_read_it():
    for line in ("false", "~", "0", "no"):
        err = registry_check("127.0.0.1:5000/goat",
                             {"group_vars/m/site.yml": "docker_engine_image_registry: %s\n" % line})
        assert err and "which is not text" in err, (line, err)
    assert registry_check("127.0.0.1:5000/goat",
                          {"group_vars/m/site.yml": "docker_engine_image_registry: ''\n"}) is None


def test_a_host_that_names_another_registry_is_refused_and_the_same_one_renders():
    inv = {"inventory/site.ini": "[m]\nh1\n[m:children]\nm_core\n[m_core]\nh2\n"}
    for where in ("host_vars/h1.yml", "host_vars/h1.yaml", "inventory/host_vars/h1/r.yml",
                  "group_vars/m/zz.yaml", "group_vars/m_core/x.yml"):
        err = registry_check(REG, dict(inv, **{where: "docker_engine_image_registry: other.example.internal:5443\n"}))
        assert err and "the hosts would trust one registry" in err and where in err, (where, err)
        assert registry_check(REG, dict(inv, **{where: "docker_engine_image_registry: registry.example.internal:5443\n"})) is None
    err = registry_check(REG, {"inventory/site.ini": "[m]\nh1 docker_engine_image_registry=other.example.internal:5443\n"})
    assert err and "the inventory line of host 'h1'" in err, err


def test_host_ranges_expand_as_ansible_expands_them():
    assert resolve.expand_host_range("h") == ["h"]
    assert resolve.expand_host_range("h-[1:3]") == ["h-1", "h-2", "h-3"]
    assert resolve.expand_host_range("h[01:05:2]x") == ["h01x", "h03x", "h05x"]
    assert resolve.expand_host_range("h[a:c]") == ["ha", "hb", "hc"]
    assert resolve.expand_host_range("d[01:02]-[a:b]") == ["d01-a", "d01-b", "d02-a", "d02-b"]
    assert resolve.expand_host_range("h[:1]") == ["h0", "h1"]
    for refused in ("h[01:3]", "h[a:]", "h[1:2:0]", "h[c:a]", "h[1]"):
        assert resolve.expand_host_range(refused) == [refused], refused


def test_an_inline_inventory_value_is_a_python_literal_when_it_is_one():
    assert resolve.ini_value("False") is False and resolve.ini_value("None") is None
    assert resolve.ini_value("5000") == 5000 and resolve.ini_value("007") == "007"
    assert resolve.ini_value("127.0.0.1:5000") == "127.0.0.1:5000"


GROUP_FILES = {
    "inventory/site.ini": ("[m] # the member\nh1 # a host\n"
                           "[p:children]\nm\n[top:children]\np\nzz_parent\n"
                           "[aa_other]\nh1\n[zz_parent:children]\nzz_child\n[zz_child]\nh1\n"
                           "[n]\nh1\n[unrelated]\nh9\n"),
}


def test_every_group_of_a_member_host_is_read_except_the_members_ancestors():
    files = dict(GROUP_FILES)
    for g in ("m/site", "p/x", "top/x", "aa_other/x", "zz_parent/x", "zz_child/x",
              "n/pins", "n/x", "unrelated/x", "all/x"):
        files["group_vars/%s.yml" % g] = "docker_engine_image_registry: %s\n" % g.split("/")[0]
    with Tree(files) as t:
        assert [v for _, v in t.settings("m", ("m", "n"))] == ["m", "aa_other", "n", "zz_child", "zz_parent"]
        assert [v for _, v in t.settings("m", ("m",))] == ["m", "aa_other", "n", "n", "zz_child", "zz_parent"]


def test_an_inline_vault_value_is_read_and_a_vaulted_registry_refused():
    vault = "!vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162\n"
    inv = {"inventory/site.ini": "[m]\nh1\n"}
    assert registry_check(REG, dict(inv, **{"host_vars/h1.yml": "secret: " + vault})) is None
    err = registry_check(REG, dict(inv, **{"host_vars/h1.yml": "docker_engine_image_registry: " + vault}))
    assert err and "to a vault-encrypted value" in err, err
    assert registry_check(REG, dict(inv, **{"host_vars/h1.yml":
                          "docker_engine_image_registry: !unsafe registry.example.internal:5443\n"})) is None



def test_a_merge_key_is_applied_and_a_written_key_wins():
    files = {"inventory/site.ini": "[m]\nh1\nh2\n",
             "host_vars/h1.yml": "base: &b\n  docker_engine_image_registry: merged\n<<: *b\n",
             "host_vars/h2.yml": ("base: &b\n  docker_engine_image_registry: merged\n<<: *b\n"
                                  "docker_engine_image_registry: written\n")}
    with Tree(files) as t:
        assert t.settings() == [("h1.yml", "merged"), ("h2.yml", "written")]



def test_merges_resolve_inside_out_and_the_earlier_listed_mapping_wins():
    files = {"inventory/site.ini": "[m]\nh1\nh2\nh3\n",
             "host_vars/h1.yml": "a: &a\n  docker_engine_image_registry: chained\nb: &b\n  <<: *a\n<<: *b\n",
             "host_vars/h2.yml": ("x: &x\n  docker_engine_image_registry: first\n"
                                  "y: &y\n  docker_engine_image_registry: second\n<<: [*x, *y]\n"),
             "host_vars/h3.yml": ("x: &x\n  docker_engine_image_registry: merged\n<<: [*x]\n"
                                  "docker_engine_image_registry: written\n")}
    with Tree(files) as t:
        assert t.settings() == [("h1.yml", "chained"), ("h2.yml", "first"), ("h3.yml", "written")]



def test_a_tagged_registry_value_reads_as_ansible_reads_it():
    files = {"inventory/site.ini": "[m]\nh1\nh2\nh3\nh4\n",
             "host_vars/h1.yml": "docker_engine_image_registry: !unsafe 5\n",
             "host_vars/h2.yml": "docker_engine_image_registry: !unsafe\n",
             "host_vars/h3.yml": "docker_engine_image_registry: !unsafe '5'\n",
             "host_vars/h4.yml": "docker_engine_image_registry: !unsafe 'reg.example:5443'\n"}
    with Tree(files) as t:
        assert [v for _, v in t.settings()] == [5, None, 5, "reg.example:5443"]


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok   " + name)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print("FAIL %s: %s" % (name, e))
    sys.exit(1 if failed else 0)

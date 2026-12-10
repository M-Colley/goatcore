# SPDX-License-Identifier: Apache-2.0
"""ops/operators/validate.py, past the identity-grammar gate that
ops/operators/test_validate_grammar.py covers: the shape classifier, the
--report table with its cross-manifest drift and failures, the --json records,
the plain mode and the usage errors. Manifests come from the committed
*.yml.example templates, written under their handle."""
import copy
import importlib.util
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops/operators"
spec = importlib.util.spec_from_file_location("operators_validate", OPS / "validate.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def example(name: str) -> dict:
    return yaml.safe_load((OPS / name).read_text())


def write(d: Path, data: dict, name: str | None = None) -> Path:
    p = d / f"{name or data['identity']['handle']}.yml"
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    return p


def operator() -> dict:
    """example.yml.example with ory_site.groups emptied: the template lists OBSERVER
    there, which the schema's group list no longer has."""
    data = example("example.yml.example")
    data["ory_site"]["groups"] = []
    return data


def vendor(handle: str, display: str, cert: str | None = None) -> dict:
    data = example("example-vendor.yml.example")
    data["identity"]["handle"] = handle
    data["vendor"]["display_name"] = display
    if cert:
        data["zenoh"]["trial"]["vendor"] = cert
    return data


# --- classify_shape -----------------------------------------------------------

def shape(groups, vendor_block=None, zenoh=None):
    data = {"netbird": {"auto_groups": groups}}
    if vendor_block is not None:
        data["vendor"] = vendor_block
    if zenoh is not None:
        data["zenoh"] = zenoh
    return v.classify_shape(data)


def test_vendor_primary_names_the_vendor_and_its_cert():
    assert shape(["VENDOR"], {"display_name": "Acme"}, {"enabled": True, "trial": {"vendor": "org59x"}}) == \
        ("vendor-primary", "Acme (cert=org59x)")
    assert shape(["DEVELOPER"], {"display_name": "Acme"}, {"enabled": True}) == ("vendor-primary", "Acme (cert=?)")


def test_vendor_sibling_is_a_vendor_without_zenoh():
    assert shape(["VENDOR"], {"display_name": "Acme"}, {"enabled": False}) == ("vendor-sibling", "Acme")
    assert shape(["DEVELOPER"], {"display_name": "Acme"}) == ("vendor-sibling", "Acme")


def test_a_vendor_with_an_observer_cert_only_is_neither_primary_nor_sibling():
    assert shape(["VENDOR"], {"display_name": "Acme"}, {"enabled": True, "observer": True})[0] == "unclassifiable"


def test_operator_lists_its_groups_sorted():
    assert shape(["OPERATOR", "ADMIN"]) == ("operator", "groups=ADMIN,OPERATOR")
    assert shape(["MGMT-HOST"]) == ("operator", "groups=MGMT-HOST")


def test_an_operator_with_a_vendor_block_is_unclassifiable():
    assert shape(["ADMIN"], {"display_name": "Acme"}) == \
        ("unclassifiable", "auto_groups=['ADMIN'] vendor_block=True zenoh=False")


def test_browse_is_observer_only_and_never_publishes():
    assert shape(["OBSERVER"]) == ("browse", "OBSERVER-only (—)")
    assert shape(["OBSERVER"], {"display_name": "Acme"}, {"enabled": True, "observer": True}) == \
        ("browse", "OBSERVER-only (Acme) +observer-cert")
    assert shape(["OBSERVER"], None, {"enabled": True})[0] == "unclassifiable"
    assert shape(["OBSERVER", "ADMIN"]) == ("operator", "groups=ADMIN,OBSERVER")
    assert shape(["OBSERVER", "VENDOR"])[0] == "unclassifiable"


def test_no_group_is_unclassifiable_and_says_what_it_saw():
    assert shape([], None, {"enabled": True}) == ("unclassifiable", "auto_groups=[] vendor_block=False zenoh=True")


# --- small parts --------------------------------------------------------------

def test_split_error_splits_on_the_first_separator_only():
    assert v._split_error("netbird.role: 'x' is not one of ['a: b']") == \
        {"loc": "netbird.role", "message": "'x' is not one of ['a: b']"}
    assert v._split_error("empty manifest") == {"loc": "", "message": "empty manifest"}


def test_gather_reads_top_level_and_one_env_level_and_skips_the_rest(tmp_path):
    for rel in ("a.yml", "t.yml.example", "zagros/c.yml", "zagros/x.yml.example", "out/o.yml",
                "schema/s.yml", "test-revoke/r.yml", "zagros/deep/d.yml", "notes.txt"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x: 1\n")
    assert [p.relative_to(tmp_path).as_posix() for p in v._gather_manifests(tmp_path)] == ["a.yml", "zagros/c.yml"]


def test_validate_manifest_reports_a_missing_an_empty_and_a_misnamed_file(tmp_path):
    validator = v.Draft7Validator(v.load_schema())
    assert v.validate_manifest(tmp_path / "nope.yml", validator) == [f"file not found: {tmp_path / 'nope.yml'}"]
    (tmp_path / "empty.yml").write_text("")
    assert v.validate_manifest(tmp_path / "empty.yml", validator) == ["empty manifest"]
    (tmp_path / "bad.yml").write_text("a: [\n")
    assert v.validate_manifest(tmp_path / "bad.yml", validator)[0].startswith("YAML parse error: ")
    p = write(tmp_path, operator(), name="someone-else")
    assert v.validate_manifest(p, validator) == [
        "<filename>: handle 'alice-smith' does not match filename stem 'someone-else'. "
        "Rename file to 'alice-smith.yml' or fix identity.handle."]
    assert v.validate_manifest(write(tmp_path, operator()), validator) == []


def test_a_template_is_not_held_to_its_filename(tmp_path):
    validator = v.Draft7Validator(v.load_schema())
    p = tmp_path / "anything.yml.example"
    p.write_text(yaml.safe_dump(operator(), sort_keys=False))
    assert v.validate_manifest(p, validator) == []


# --- --report -----------------------------------------------------------------

def test_report_of_an_empty_directory_says_so(tmp_path, capsys):
    assert v.main(["validate.py", "--report", str(tmp_path)]) == 0
    assert capsys.readouterr().out == f"(no manifests at {tmp_path})\n"


def test_report_tables_every_shape_and_passes_when_all_classify(tmp_path, capsys):
    write(tmp_path, operator())
    write(tmp_path, vendor("acme-corp-jane", "Acme Corporation", "org59x"))
    assert v.main(["validate.py", "--report", str(tmp_path)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["manifest", "shape", "detail"]
    assert out[2].split() == ["acme-corp-jane.yml", "vendor-primary", "Acme", "Corporation", "(cert=org59x)"]
    assert out[3].split() == ["alice-smith.yml", "operator", "groups=OPERATOR"]
    assert out[-3:] == ["summary:", "  vendor-primary    1", "  operator          1"]


def test_report_flags_a_shared_prefix_and_an_orphan_sibling(tmp_path, capsys):
    write(tmp_path, vendor("acme-corp-jane", "Acme Corporation", "org59x"))
    write(tmp_path, vendor("acme-corp-john", "Acme Corporation", "org59x"))
    sibling = vendor("other-org-sam", "Other Org")
    sibling["zenoh"] = {"enabled": False}
    write(tmp_path, sibling)
    assert v.main(["validate.py", "--report", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "cross-manifest drift:\n" in out
    assert "  duplicate primary prefix  org59x: acme-corp-jane.yml, acme-corp-john.yml\n" in out
    assert "  orphan sibling     Other Org: other-org-sam.yml\n" in out
    assert "failures:" not in out


def test_report_fails_and_lists_an_invalid_manifest_with_its_errors(tmp_path, capsys):
    write(tmp_path, operator())
    (tmp_path / "broken.yml").write_text("identity: {}\n")
    assert v.main(["validate.py", "--report", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "  INVALID           1\n" in out
    tail = out.split("failures:\n", 1)[1].splitlines()
    assert tail[0] == "  broken.yml: INVALID"
    assert tail[1].startswith("    - ")


def test_report_of_a_missing_directory_is_a_usage_error(tmp_path, capsys):
    assert v.main(["validate.py", "--report", str(tmp_path / "nope")]) == 2
    assert "--report directory does not exist" in capsys.readouterr().err


# --- --json and the plain mode ------------------------------------------------

def test_json_gives_one_record_per_file(tmp_path, capsys):
    good = write(tmp_path, operator())
    missing = tmp_path / "nope.yml"
    assert v.main(["validate.py", "--json", str(good), str(missing)]) == 1
    recs = json.loads(capsys.readouterr().out)
    assert recs == [
        {"file": str(good), "ok": True, "errors": [], "shape": "operator", "detail": "groups=OPERATOR"},
        {"file": str(missing), "ok": False, "errors": [{"loc": "file not found", "message": str(missing)}],
         "shape": None, "detail": None},
    ]


def test_json_of_valid_files_exits_zero(tmp_path, capsys):
    assert v.main(["validate.py", "--json", str(write(tmp_path, operator()))]) == 0
    assert json.loads(capsys.readouterr().out)[0]["ok"] is True


def test_json_with_no_file_is_a_usage_error(capsys):
    assert v.main(["validate.py", "--json"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("[]\nUsage: validate.py --json")


def test_plain_mode_prints_ok_and_fail_per_file(tmp_path, capsys):
    good = write(tmp_path, operator())
    bad = tmp_path / "nope.yml"
    assert v.main(["validate.py", str(good)]) == 0
    assert capsys.readouterr().out == f"OK:   {good}\n"
    assert v.main(["validate.py", str(good), str(bad)]) == 1
    assert capsys.readouterr().out == f"OK:   {good}\nFAIL: {bad}\n  - file not found: {bad}\n"


def test_no_argument_is_a_usage_error(capsys):
    assert v.main(["validate.py"]) == 2
    assert capsys.readouterr().err.startswith("Usage: validate.py <manifest.yml>")


def test_dates_are_validated_as_iso_strings(tmp_path):
    data = copy.deepcopy(operator())
    assert not isinstance(data["identity"]["added"], str)  # PyYAML reads a bare date as a date
    validator = v.Draft7Validator(v.load_schema())
    assert v.validate_manifest(write(tmp_path, data), validator) == []

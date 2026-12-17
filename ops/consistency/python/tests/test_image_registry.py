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

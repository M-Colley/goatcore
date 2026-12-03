#!/usr/bin/env python3
"""Which CA key phase 8 signs with: the one rule, read by phase 8
(mint-peering-leaves.sh, through the command below) and by both of plan's
checks (preflight.py's inputs row and preflight_live.check_signing_ca), so a
plan that reads ready never meets a phase 8 that refuses the same key.

A key file (FED_CA_KEY) wins. Otherwise the deployment's age-encrypted key
(FED_CA_KEY_AGE) is opened only with the opt-in, FED_CA_KEY_FROM_AGE=1, which
goatbuilder sets from goat_federation_ca_key_from_age: true in the edge
group's vars. Nothing here opens a key.

    ca_key_source.py <FED_CA_KEY> <FED_CA_KEY_AGE> <FED_CA_KEY_FROM_AGE>

prints one of: file, age, age-not-opted-in, none.
"""
import sys

OPT_IN = "goat_federation_ca_key_from_age: true in the edge group's vars, or FED_CA_KEY_FROM_AGE=1"


def phase8_ca_key(ca_key, ca_key_age, from_age):
    """(kind, path): ("file", FED_CA_KEY), ("age", FED_CA_KEY_AGE) with the
    opt-in, ("age-not-opted-in", FED_CA_KEY_AGE) without it, or ("none", "")."""
    if ca_key:
        return "file", ca_key
    if ca_key_age:
        return ("age" if from_age == "1" else "age-not-opted-in"), ca_key_age
    return "none", ""


def from_env(env):
    """phase8_ca_key over an environment mapping, as phase 8 reads it."""
    return phase8_ca_key(env.get("FED_CA_KEY", ""), env.get("FED_CA_KEY_AGE", ""),
                         env.get("FED_CA_KEY_FROM_AGE", ""))


def main(argv):
    if len(argv) != 3:
        print("usage: ca_key_source.py <FED_CA_KEY> <FED_CA_KEY_AGE> <FED_CA_KEY_FROM_AGE>", file=sys.stderr)
        return 2
    print(phase8_ca_key(*argv)[0])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

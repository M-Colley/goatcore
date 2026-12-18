"""Each Go FIPS image keeps its fips140 mode under the GODEBUG a compose file sets.

A Go FIPS image (a Dockerfile under ops/ or signal-server/ that builds with
GOFIPS140) runs the Go Cryptographic Module in the mode GODEBUG's fips140 key
names. An image can carry that mode two ways: as the binary's built-in default
(a `godebug fips140=only` line in go.mod, in the tree or added at build, so it
is in DefaultGODEBUG), or as an image ENV GODEBUG. A compose file's GODEBUG replaces the image's ENV, while Go
applies GODEBUG one key at a time over the built-in default. So:

  - goat-traefik-fips and signal-server carry fips140=only built in: the build
    fails unless DefaultGODEBUG has it, and the image sets no GODEBUG
    (docs/design/validated-encryption-every-hop.md row 8);
  - no compose file sets a GODEBUG with a fips140 value other than only on a
    Go FIPS service;
  - no compose file sets a GODEBUG without fips140=only on a service whose
    image still carries its fips140 mode as an ENV, since that GODEBUG would
    drop the mode.

A service is a Go FIPS service when its name or image names one of GO_FIPS's
keys. Every Dockerfile that builds with GOFIPS140 has a row in GO_FIPS.

Run: python3 tests/test_go_fips_services_keep_fips140.py
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
GODEBUG = re.compile(r"""GODEBUG["']?\s*[=:]\s*["']?([^"'\s#]*)""")
IMAGE = re.compile(r"^\s+image:\s*(.*)$", re.M)

# Each Go FIPS Dockerfile, with the names a compose service or its image carries
# when it runs that image (lower case, "_" read as "-").
GO_FIPS = {
    "ops/traefik-fips/Dockerfile": ("traefik",),
    "signal-server/Dockerfile": ("signal-server",),
    "ops/oauth2-proxy-fips/Dockerfile": ("oauth2-proxy",),
    "ops/ory-fips/Dockerfile": ("kratos", "hydra"),
    "ops/spire-fips/Dockerfile": ("spire",),
    "ops/netbird/Dockerfile": ("netbird-mgmt", "management"),
    "ops/netbird-relay-fips/Dockerfile": ("netbird-relay",),
    "ops/door-admit/Dockerfile": ("door-admit",),
    "ops/goat-id-console/Dockerfile": ("id-console",),
    "ops/goat-zenoh-portal/Dockerfile": ("zenoh-portal",),
    "ops/admit-audit/Dockerfile": ("admit-audit",),
    "ops/onboard-runner/Dockerfile": ("onboard-runner",),
    "ops/snitch/Dockerfile": ("snitch",),
    "ops/signal-federation-probe/Dockerfile": ("signal-federation-probe",),
    "ops/mgmt-host-bootstrap/Dockerfile": ("mgmt-host-bootstrap",),
    "ops/advisory-watch/Dockerfile": ("advisory-watch",),
}
# Images that carry fips140=only as the binary's built-in default.
BUILT_IN = ("ops/traefik-fips/Dockerfile", "signal-server/Dockerfile")
# Names that contain a key but are not Go FIPS images.
NOT_GO = ("kratos-selfservice-ui",)


def go_fips_dockerfiles():
    found = [p for p in sorted((ROOT / "ops").rglob("Dockerfile")) if p.is_file()]
    found.append(ROOT / "signal-server/Dockerfile")
    return [p.relative_to(ROOT).as_posix() for p in found if "GOFIPS140=" in p.read_text()]


def built_in(dockerfile):
    """True when the build makes fips140=only the binary's default, checks it, and sets no ENV GODEBUG."""
    text = (ROOT / dockerfile).read_text()
    gomod = (ROOT / dockerfile).parent / "go.mod"
    in_gomod = gomod.is_file() and re.search(r"(?m)^godebug fips140=only$", gomod.read_text()) is not None
    return ((in_gomod or re.search(r"(?m)^RUN go mod edit -godebug=fips140=only$", text) is not None)
            and "DefaultGODEBUG=(.*,)?fips140=only(,.*)?$" in text
            and re.search(r"(?m)^ENV\s+GODEBUG", text) is None)


def compose_files():
    for p in sorted((ROOT / "ops").rglob("*compose*")):
        if p.is_file() and p.name.endswith((".yml", ".yml.j2")):
            yield p


def services(text):
    """(service, its lines as (line number, text)) for each service under services:."""
    out, in_services, name, block = [], False, None, []
    for no, t in enumerate(text.splitlines(), 1):
        if re.match(r"^services:\s*$", t):
            in_services = True
            continue
        if in_services and re.match(r"^\S", t) and not t.startswith("#") and not t.startswith("{"):
            if name is not None:
                out.append((name, block))
            in_services, name, block = False, None, []
            continue
        if not in_services:
            continue
        m = SERVICE.match(t)
        if m:
            if name is not None:
                out.append((name, block))
            name, block = m.group(1), []
        elif name is not None:
            block.append((no, t))
    if name is not None:
        out.append((name, block))
    return out


def images_of(name, block):
    """The GO_FIPS Dockerfiles a service runs, by its name and image line."""
    body = "\n".join(t for _, t in block)
    said = " ".join([name] + IMAGE.findall(body)).lower().replace("_", "-")
    for n in NOT_GO:
        said = said.replace(n, "")
    return [d for d, keys in GO_FIPS.items() if any(k in said for k in keys)]


def godebugs(block):
    """(line number, value) for each GODEBUG the service sets, comments left out."""
    out = []
    for no, t in block:
        if t.lstrip().startswith("#"):
            continue
        m = GODEBUG.search(t)
        if m:
            out.append((no, m.group(1)))
    return out


def defects(text, built=None):
    """One line per GODEBUG that would change a Go FIPS service's fips140 mode."""
    built = BUILT_IN if built is None else built
    out = []
    for name, block in services(text):
        runs = images_of(name, block)
        if not runs:
            continue
        for no, val in godebugs(block):
            fips = [k.split("=", 1)[1] if "=" in k else "" for k in val.split(",") if k.split("=")[0] == "fips140"]
            if any(f != "only" for f in fips):
                out.append("%d service %s GODEBUG=%s sets fips140 to other than only" % (no, name, val))
            elif not fips and any(d not in built for d in runs):
                env = [d for d in runs if d not in built]
                out.append("%d service %s GODEBUG=%s replaces the ENV GODEBUG of %s" % (no, name, val, ", ".join(env)))
    return out


class GoFipsServicesKeepFips140(unittest.TestCase):
    def test_the_built_in_images_carry_fips140_only_in_the_binary(self):
        for d in BUILT_IN:
            self.assertTrue(built_in(d), d + ": go mod edit -godebug=fips140=only, the DefaultGODEBUG check, no ENV GODEBUG")

    def test_every_go_fips_dockerfile_has_a_row(self):
        found = go_fips_dockerfiles()
        self.assertIn("signal-server/Dockerfile", found)
        self.assertEqual(sorted(set(found) - set(GO_FIPS)), [], "add each to GO_FIPS with the names its services carry")
        self.assertEqual(sorted(set(GO_FIPS) - set(found)), [], "a GO_FIPS row names a Dockerfile that no longer builds with GOFIPS140")

    def test_no_compose_godebug_changes_a_go_fips_service_mode(self):
        files = list(compose_files())
        self.assertGreater(len(files), 0)
        found = []
        for p in files:
            for d in defects(p.read_text()):
                found.append("%s:%s" % (p.relative_to(ROOT), d))
        self.assertEqual(found, [])

    def test_the_services_that_set_godebug_today_are_seen(self):
        # Traefik in both compose files and signal-a in two set a GODEBUG with
        # multipathtcp=0; each is read as a Go FIPS service, so the check above
        # covers it. With the value cut to multipathtcp=0, an ENV image would
        # be caught, and with fips140=on any image would.
        for rel, svc, image in (("ops/compose/mgmt-host/docker-compose.yml", "traefik", "ops/traefik-fips/Dockerfile"),
                                ("ops/compose/mgmt-host/docker-compose.yml", "signal-a", "signal-server/Dockerfile"),
                                ("ops/compose/relay-health-standalone/docker-compose.public.yml", "traefik", "ops/traefik-fips/Dockerfile"),
                                ("ops/netbird-loadtest/stack/compose.yml", "signal-a", "signal-server/Dockerfile")):
            text = (ROOT / rel).read_text()
            block = dict(services(text))[svc]
            self.assertIn(image, images_of(svc, block), rel + " " + svc)
            vals = [v for _, v in godebugs(block)]
            self.assertTrue(any("multipathtcp=0" in v.split(",") for v in vals), rel + " " + svc)
            cut = text
            for v in vals:
                cut = cut.replace("GODEBUG=" + v, "GODEBUG=multipathtcp=0")
            self.assertTrue(any(svc in d for d in defects(cut, built=())), rel + " " + svc + ": an ENV image would be caught")
            on = cut.replace("GODEBUG=multipathtcp=0", "GODEBUG=multipathtcp=0,fips140=on")
            self.assertTrue(any(svc in d for d in defects(on)), rel + " " + svc + ": fips140=on would be caught")

    def test_the_scan_reads_each_form(self):
        sample = (
            "services:\n"
            "  front:\n"
            "    image: ghcr.io/x/goat-traefik-fips:sha-1\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0\n"
            "  edge-traefik:\n"
            "    environment:\n"
            "      GODEBUG: \"fips140=on\"\n"
            "  hydra:\n"
            "    image: ${ORY_HYDRA_IMAGE}\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0\n"
            "  ui:\n"
            "    image: oryd/kratos-selfservice-ui-node:v1\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0\n"
            "  hydra-b:\n"
            "    image: ${ORY_HYDRA_IMAGE}\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0,fips140=only\n"
            "  other:\n"
            "    image: nginx\n"
            "    environment:\n"
            "      - GODEBUG=fips140=on\n"
            "volumes:\n"
            "  traefik:\n"
            "    environment:\n"
            "      - GODEBUG=fips140=on\n"
        )
        self.assertEqual(defects(sample), [
            "8 service edge-traefik GODEBUG=fips140=on sets fips140 to other than only",
            "12 service hydra GODEBUG=multipathtcp=0 replaces the ENV GODEBUG of ops/ory-fips/Dockerfile",
        ])


if __name__ == "__main__":
    unittest.main()

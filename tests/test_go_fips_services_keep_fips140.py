"""Each Go FIPS image keeps its fips140 mode under the GODEBUG a compose file sets.

A Go FIPS image (a Dockerfile under ops/ or signal-server/ that builds with
GOFIPS140) runs the Go Cryptographic Module in the mode GODEBUG's fips140 key
names: only for most services, on for the ones whose Dockerfile says they need
it (Hydra, SPIRE server, the FIPS NetBird management image and relay). An image
carries that mode two ways: as an ENV GODEBUG in the image stage the service
runs, or as the binary's built-in default (a `godebug fips140=only` line in
go.mod, checked in DefaultGODEBUG; a `//go:debug fips140=` line in the main
package; otherwise on, the default of a GOFIPS140 build). A stage whose binary is
built without GOFIPS140, such as the fleet's NetBird management, runs with the
mode off. A compose file's GODEBUG replaces the image's ENV, while Go applies
GODEBUG one key at a time over the built-in default. So:

  - goat-traefik-fips and signal-server build fips140=only in: the build fails
    unless DefaultGODEBUG has it, and the image sets no GODEBUG
    (docs/design/validated-encryption-every-hop.md row 8);
  - a compose GODEBUG that names fips140 names the mode of the image stage the
    service runs;
  - a compose GODEBUG without fips140 is set only on a service whose image
    carries its mode built in, since it would drop an ENV mode;
  - signal-server is judged as the image its pins name today, which carries
    fips140=only as an ENV, until the pins move to an image built from this
    Dockerfile (DEPLOYED_ENV).

A service is a Go FIPS service when its image, or its name when the image
names none, names one of GO_FIPS's keys. Every Dockerfile that builds with GOFIPS140 has a row in GO_FIPS.

Run: python3 tests/test_go_fips_services_keep_fips140.py
"""
import pathlib
import re
import shlex
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
GODEBUG = re.compile(r"""GODEBUG["']?\s*[=:]\s*["']?([^"'\s#]*)""")
# An image line's value, without a trailing YAML comment.
IMAGE = re.compile(r"^\s+image:\s*(.*?)(?:\s+#.*)?$", re.M)

# Each Go FIPS Dockerfile, with the names a compose service or its image carries
# when it runs that image (lower case, "_" read as "-"), and the image stage each
# name runs (None: the last stage). The first name that matches decides, so a
# longer name goes before one it contains.
GO_FIPS = {
    "ops/traefik-fips/Dockerfile": (("traefik", None),),
    "signal-server/Dockerfile": (("signal-server", None),),
    "ops/oauth2-proxy-fips/Dockerfile": (("oauth2-proxy", "oauth2-proxy"),),
    "ops/ory-fips/Dockerfile": (("kratos", "kratos"), ("hydra", "hydra")),
    "ops/spire-fips/Dockerfile": (("spire-server", "spire-server"), ("spire-agent", "spire-agent")),
    "ops/netbird/Dockerfile": (("netbird-mgmt-fips", "fips"), ("netbird-mgmt", "runtime"), ("management", "runtime")),
    "ops/netbird-relay-fips/Dockerfile": (("netbird-relay", "relay"),),
    "ops/door-admit/Dockerfile": (("door-admit", None),),
    "ops/goat-id-console/Dockerfile": (("id-console", None),),
    "ops/goat-zenoh-portal/Dockerfile": (("zenoh-portal", None),),
    "ops/admit-audit/Dockerfile": (("admit-audit", None),),
    "ops/onboard-runner/Dockerfile": (("onboard-runner", None),),
    "ops/snitch/Dockerfile": (("snitch", None),),
    "ops/signal-federation-probe/Dockerfile": (("signal-federation-probe", None),),
    "ops/mgmt-host-bootstrap/Dockerfile": (("mgmt-host-bootstrap", None),),
    "ops/advisory-watch/Dockerfile": (("advisory-watch", None),),
}
# Images that build fips140=only into the binary's default.
BUILT_IN = ("ops/traefik-fips/Dockerfile", "signal-server/Dockerfile")
# Images whose main package sets the binary's default with a //go:debug line.
GO_DEBUG_FILE = {
    "ops/admit-audit/Dockerfile": "ops/admit-audit/fips.go",
    "ops/advisory-watch/Dockerfile": "ops/advisory-watch/fips.go",
    "ops/goat-zenoh-portal/Dockerfile": "ops/goat-zenoh-portal/cmd/portal/fips.go",
    "ops/mgmt-host-bootstrap/Dockerfile": "ops/mgmt-host-bootstrap/fips.go",
    "ops/onboard-runner/Dockerfile": "ops/onboard-runner/fips.go",
    "ops/signal-federation-probe/Dockerfile": "ops/signal-federation-probe/fips.go",
    "ops/snitch/Dockerfile": "ops/snitch/cmd/snitch/fips.go",
}
# Images whose pinned digests were built before the Dockerfile moved the mode
# into the binary: the deployed image still carries this mode as an ENV GODEBUG.
# A row goes when the fleet and load-test pins name an image built from the
# current Dockerfile.
DEPLOYED_ENV = {"signal-server/Dockerfile": "only"}
FROM = re.compile(r"^FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.I)
ENV = re.compile(r"^ENV\s+(.*)$", re.I)
COPY_FROM = re.compile(r"^COPY\s+(?:--\S+\s+)*--from=(\S+)", re.I)
GO_DEBUG = re.compile(r"(?m)^//go:debug fips140=(\w+)\s*$")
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


def fips140_of(value):
    """The fips140 values a GODEBUG value names, in order."""
    return [k.split("=", 1)[1] if "=" in k else "" for k in value.split(",") if k.split("=")[0] == "fips140"]


def instructions(text):
    """A Dockerfile's lines with each backslash continuation joined to the line it continues."""
    out, held = [], None
    for t in text.splitlines():
        if t.lstrip().startswith("#"):
            if held is None:
                out.append(t)
            continue
        if t.rstrip().endswith("\\"):
            held = (held or "") + t.rstrip()[:-1]
            continue
        out.append((held or "") + t)
        held = None
    if held is not None:
        out.append(held)
    return out


def env_godebug(line):
    """The GODEBUG value an ENV instruction sets ("" clears it), None when it sets none."""
    m = ENV.match(line)
    if not m:
        return None
    try:
        words = shlex.split(m.group(1))
    except ValueError:
        return None
    if not words:
        return None
    if "=" not in words[0]:
        return " ".join(words[1:]) if words[0] == "GODEBUG" else None
    found = None
    for w in words:
        key, _, value = w.partition("=")
        if key == "GODEBUG":
            found = value
    return found


def stages(dockerfile):
    """(name, base, lines) for each stage of a Dockerfile, in order."""
    out = []
    for t in instructions((ROOT / dockerfile).read_text()):
        m = FROM.match(t)
        if m:
            out.append((m.group(2), m.group(1), []))
        elif out:
            out[-1][2].append(t)
    return out


def links_module(stage_list, name):
    """True when a stage, or one it is built from or copies from, builds with GOFIPS140."""
    by_name = {s[0]: i for i, s in enumerate(stage_list) if s[0]}
    start = len(stage_list) - 1 if name is None else by_name[name]
    todo, seen = [start], {start}
    while todo:
        _, base, lines = stage_list[todo.pop()]
        lines = [t for t in lines if not t.lstrip().startswith("#")]
        if any("GOFIPS140=" in t for t in lines):
            return True
        copied = [m.group(1) for m in map(COPY_FROM.match, lines) if m]
        # COPY --from names a stage, or gives its position counted from 0.
        found = [by_name.get(base)] + [int(n) if n.isdigit() else by_name.get(n) for n in copied]
        for i in found:
            if i is not None and i < len(stage_list) and i not in seen:
                seen.add(i)
                todo.append(i)
    return False


def go_debug(dockerfile):
    """The fips140 mode the //go:debug line of a Dockerfile's main package sets, None without a row."""
    if dockerfile not in GO_DEBUG_FILE:
        return None
    found = GO_DEBUG.findall((ROOT / GO_DEBUG_FILE[dockerfile]).read_text())
    if len(found) != 1:
        raise ValueError("%s: want one //go:debug fips140 line, found %d" % (GO_DEBUG_FILE[dockerfile], len(found)))
    return found[0]


def image_mode(dockerfile, stage=None):
    """(mode, "env" or "built-in") of the image a Dockerfile stage builds, as the Dockerfile reads now."""
    all_stages = stages(dockerfile)
    by_name = {n: (b, ls) for n, b, ls in all_stages if n}
    name = stage if stage is not None else all_stages[-1][0]
    base, lines = (by_name[name] if name is not None else all_stages[-1][1:])
    # The latest ENV GODEBUG, in this stage or the ones it is built from,
    # replaces every earlier one; without fips140 it leaves the binary default.
    latest = None
    while latest is None:
        for t in reversed(lines):
            latest = env_godebug(t)
            if latest is not None:
                break
        if latest is not None or base not in by_name:
            break
        base, lines = by_name[base]
    if latest is not None and fips140_of(latest):
        return fips140_of(latest)[-1], "env"
    if not links_module(all_stages, name):
        return "off", "built-in"
    return ("only" if built_in(dockerfile) else go_debug(dockerfile) or "on"), "built-in"


def deployed_mode(dockerfile, stage=None):
    """(mode, how it is carried) of the image a service runs, with DEPLOYED_ENV applied."""
    if dockerfile in DEPLOYED_ENV:
        return DEPLOYED_ENV[dockerfile], "env"
    return image_mode(dockerfile, stage)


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
    """The (GO_FIPS Dockerfile, stage) pairs a service runs: by its image line, by its name when the image names none."""
    body = "\n".join(t for _, t in block)
    for said in (" ".join(IMAGE.findall(body)), name):
        said = said.lower().replace("_", "-")
        for n in NOT_GO:
            said = said.replace(n, "")
        out = []
        for d, keys in GO_FIPS.items():
            hit = [s for k, s in keys if k in said]
            if hit:
                out.append((d, hit[0]))
        if out:
            return out
    return []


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


def defects(text, mode=None):
    """One line per GODEBUG that would change a Go FIPS service's fips140 mode.

    mode(dockerfile, stage) gives (mode, "env" or "built-in"); deployed_mode by default.
    """
    mode = deployed_mode if mode is None else mode
    out = []
    for name, block in services(text):
        runs = images_of(name, block)
        if not runs:
            continue
        modes = {(d, s): mode(d, s) for d, s in runs}
        wanted = sorted({m for m, _ in modes.values()})
        for no, val in godebugs(block):
            fips = fips140_of(val)
            if fips and (len(wanted) != 1 or any(f != wanted[0] for f in fips)):
                out.append("%d service %s GODEBUG=%s sets fips140 other than %s, the mode its image runs"
                           % (no, name, val, " or ".join(wanted)))
            elif not fips and any(how == "env" for _, how in modes.values()):
                env = sorted({d for (d, _), (_, how) in modes.items() if how == "env"})
                out.append("%d service %s GODEBUG=%s replaces the ENV GODEBUG of %s" % (no, name, val, ", ".join(env)))
    return out


class GoFipsServicesKeepFips140(unittest.TestCase):
    def test_the_built_in_images_carry_fips140_only_in_the_binary(self):
        for d in BUILT_IN:
            self.assertTrue(built_in(d), d + ": go mod edit -godebug=fips140=only, the DefaultGODEBUG check, no ENV GODEBUG")

    def test_each_image_mode_is_read_from_its_stage(self):
        for d, stage, want in (("ops/ory-fips/Dockerfile", "kratos", ("on", "env")),
                               ("ops/ory-fips/Dockerfile", "hydra", ("on", "env")),
                               ("ops/spire-fips/Dockerfile", "spire-server", ("on", "env")),
                               ("ops/spire-fips/Dockerfile", "spire-agent", ("only", "env")),
                               ("ops/netbird/Dockerfile", "fips", ("on", "env")),
                               ("ops/netbird/Dockerfile", "runtime", ("off", "built-in")),
                               ("ops/netbird-relay-fips/Dockerfile", "relay", ("on", "env")),
                               ("ops/door-admit/Dockerfile", None, ("only", "env")),
                               ("ops/traefik-fips/Dockerfile", None, ("only", "built-in")),
                               ("signal-server/Dockerfile", None, ("only", "built-in")),
                               ("ops/admit-audit/Dockerfile", None, ("only", "built-in")),
                               ("ops/advisory-watch/Dockerfile", None, ("only", "built-in")),
                               ("ops/goat-zenoh-portal/Dockerfile", None, ("only", "built-in")),
                               ("ops/mgmt-host-bootstrap/Dockerfile", None, ("only", "built-in")),
                               ("ops/onboard-runner/Dockerfile", None, ("only", "built-in")),
                               ("ops/signal-federation-probe/Dockerfile", None, ("only", "built-in")),
                               ("ops/snitch/Dockerfile", None, ("only", "built-in"))):
            self.assertEqual(image_mode(d, stage), want, "%s %s" % (d, stage))
        self.assertEqual(deployed_mode("signal-server/Dockerfile"), ("only", "env"))

    def test_a_later_env_godebug_replaces_an_earlier_one(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp) / "Dockerfile"
            for text, want in (
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG=fips140=only\nENV GODEBUG=multipathtcp=0\n", ("on", "built-in")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nENV GODEBUG=fips140=only\n"
                     "FROM build AS run\nENV GODEBUG=multipathtcp=0\n", ("on", "built-in")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nENV GODEBUG=fips140=only\n"
                     "FROM build AS run\n", ("only", "env")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG=fips140=on\nENV OTHER=1 GODEBUG=fips140=only\n", ("only", "env")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG=fips140=on\nENV OTHER=1 \\\n    GODEBUG=fips140=only\n", ("only", "env")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG fips140=only\n", ("only", "env")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG=fips140=only\nENV GODEBUG=\"\"\n", ("on", "built-in")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "# build: docker build \\\n#   -t x .\nENV GODEBUG=fips140=only\n", ("only", "env")),
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build\nFROM scratch AS run\nCOPY --from=build /a /a\n"
                     "ENV GODEBUG=fips140=\\\nonly\n", ("only", "env"))):
                d.write_text(text)
                self.assertEqual(image_mode(str(d), "run"), want, text)

    def test_copy_from_a_stage_position_links_that_stage(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp) / "Dockerfile"
            for text, want in (
                    ("FROM golang AS build\nRUN GOFIPS140=v1.0.0 go build -o /a .\nFROM scratch AS run\nCOPY --from=0 /a /a\n",
                     ("on", "built-in")),
                    ("FROM golang\nRUN GOFIPS140=v1.0.0 go build -o /a .\nFROM scratch AS run\nCOPY --from=0 /a /a\n",
                     ("on", "built-in")),
                    ("FROM golang AS build\nRUN go build -o /a .\nFROM scratch AS run\nCOPY --from=0 /a /a\n",
                     ("off", "built-in"))):
                d.write_text(text)
                self.assertEqual(image_mode(str(d), "run"), want, text)

    def test_every_go_fips_row_names_a_stage_that_exists(self):
        for d, keys in GO_FIPS.items():
            names = [n for n, _, _ in stages(d)]
            for k, s in keys:
                if s is not None:
                    self.assertIn(s, names, "%s: %s runs stage %s" % (d, k, s))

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
            self.assertIn(image, [d for d, _ in images_of(svc, block)], rel + " " + svc)
            vals = [v for _, v in godebugs(block)]
            self.assertTrue(any("multipathtcp=0" in v.split(",") for v in vals), rel + " " + svc)
            cut = text
            for v in vals:
                cut = cut.replace("GODEBUG=" + v, "GODEBUG=multipathtcp=0")
            as_env = lambda d, s: (deployed_mode(d, s)[0], "env")
            self.assertTrue(any(svc in d for d in defects(cut, mode=as_env)), rel + " " + svc + ": an ENV image would be caught")
            on = cut.replace("GODEBUG=multipathtcp=0", "GODEBUG=multipathtcp=0,fips140=on")
            self.assertTrue(any(svc in d for d in defects(on)), rel + " " + svc + ": fips140=on would be caught")

    def test_a_service_is_judged_by_the_image_it_runs(self):
        one = "services:\n  %s:\n    image: %s\n    environment:\n      - GODEBUG=%s\n"
        for name, image, value, ok in (
                ("management-a", "${NETBIRD_MGMT_IMAGE:?}", "fips140=on", False),
                ("management-a", "${NETBIRD_MGMT_IMAGE:?}", "multipathtcp=0", True),
                ("management-a", "ghcr.io/x/netbird-mgmt-fips:sha-1", "fips140=on", True),
                ("management-a", "ghcr.io/x/netbird-mgmt-fips:sha-1", "multipathtcp=0", False),
                ("snitch", "ghcr.io/x/snitch:sha-1", "fips140=on", False),
                ("snitch", "ghcr.io/x/snitch:sha-1", "fips140=only", True),
                ("snitch", "ghcr.io/x/snitch:sha-1", "multipathtcp=0", True),
                ("spire-server", "ghcr.io/x/goat-spire-agent-fips:sha-1", "fips140=only", True),
                ("spire-server", "ghcr.io/x/goat-spire-agent-fips:sha-1", "fips140=on", False),
                ("agent", "ghcr.io/x/goat-spire-agent-fips:sha-1 # spire-server", "fips140=on", False),
                ("agent", "ghcr.io/x/goat-spire-agent-fips:sha-1 # spire-server", "fips140=only", True),
                ("kratos", "ghcr.io/x/goat-hydra-fips:sha-1", "multipathtcp=0,fips140=on", True)):
            self.assertEqual(defects(one % (name, image, value)) == [], ok, "%s %s GODEBUG=%s" % (name, image, value))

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
            "  hydra-c:\n"
            "    image: ${ORY_HYDRA_IMAGE}\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0,fips140=on\n"
            "  signal-a:\n"
            "    image: ${SIGNAL_SERVER_IMAGE:?}\n"
            "    environment:\n"
            "      - GODEBUG=multipathtcp=0\n"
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
            "8 service edge-traefik GODEBUG=fips140=on sets fips140 other than only, the mode its image runs",
            "12 service hydra GODEBUG=multipathtcp=0 replaces the ENV GODEBUG of ops/ory-fips/Dockerfile",
            "20 service hydra-b GODEBUG=multipathtcp=0,fips140=only sets fips140 other than on, the mode its image runs",
            "28 service signal-a GODEBUG=multipathtcp=0 replaces the ENV GODEBUG of signal-server/Dockerfile",
        ])


if __name__ == "__main__":
    unittest.main()

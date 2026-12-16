"""Traefik's fips140=only comes from its binary and no compose file overrides it.

goat-traefik-fips (ops/traefik-fips/Dockerfile) runs the Go Cryptographic Module
under fips140=only as the binary's built-in default: the build adds
`godebug fips140=only` to Traefik's go.mod and fails unless `go version -m` shows
it in DefaultGODEBUG, and the image sets no GODEBUG
(docs/design/validated-encryption-every-hop.md row 8). A compose file's GODEBUG
replaces the image's environment, and Go applies it one key at a time, so a
GODEBUG that does not name fips140 (GODEBUG=multipathtcp=0) keeps the default
and one that names fips140 overrides it.

This test checks the build keeps the default, and that no compose file under
ops/ (YAML or Jinja template) sets a GODEBUG naming fips140 on a Traefik service,
which is a service whose name or image names traefik.

Run: python3 tests/test_traefik_fips_keeps_fips140_only.py
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "ops/traefik-fips/Dockerfile"
SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
GODEBUG = re.compile(r"""GODEBUG["']?\s*[=:]\s*["']?([^"'\s#]*)""")


def compose_files():
    for p in sorted((ROOT / "ops").rglob("*compose*")):
        if p.is_file() and p.name.endswith((".yml", ".yml.j2")):
            yield p


def overrides(text):
    """(service, line number, GODEBUG value) for each Traefik service GODEBUG naming fips140."""
    out = []
    in_services, name, block = False, None, []

    def flush():
        if name is None:
            return
        body = "\n".join(t for _, t in block)
        if "traefik" not in name.lower() and not re.search(r"^\s+image:.*traefik", body, re.M | re.I):
            return
        for no, t in block:
            if t.lstrip().startswith("#"):
                continue
            m = GODEBUG.search(t)
            if m and any(k.split("=")[0] == "fips140" for k in m.group(1).split(",")):
                out.append((name, no, m.group(1)))

    for no, t in enumerate(text.splitlines(), 1):
        if re.match(r"^services:\s*$", t):
            in_services = True
            continue
        if in_services and re.match(r"^\S", t) and not t.startswith("#") and not t.startswith("{"):
            flush()
            in_services, name, block = False, None, []
            continue
        if not in_services:
            continue
        m = SERVICE.match(t)
        if m:
            flush()
            name, block = m.group(1), []
        elif name is not None:
            block.append((no, t))
    flush()
    return out


class TraefikFips140Only(unittest.TestCase):
    def test_the_build_makes_fips140_only_the_binary_default(self):
        text = DOCKERFILE.read_text()
        self.assertRegex(text, r"(?m)^RUN go mod edit -godebug=fips140=only$")
        self.assertIn("DefaultGODEBUG=(.*,)?fips140=only(,.*)?$", text)
        self.assertNotRegex(text, r"(?m)^ENV\s+GODEBUG", "the image sets no GODEBUG; the binary carries it")

    def test_no_compose_file_overrides_fips140_on_traefik(self):
        found = []
        files = list(compose_files())
        self.assertGreater(len(files), 0)
        for p in files:
            for name, no, val in overrides(p.read_text()):
                found.append("%s:%d service %s GODEBUG=%s" % (p.relative_to(ROOT), no, name, val))
        self.assertEqual(found, [], "a GODEBUG naming fips140 overrides goat-traefik-fips's built-in fips140=only")

    def test_the_compose_traefik_services_are_seen(self):
        # The two Traefik services that set GODEBUG today are read as Traefik
        # services, so the check above covers them.
        for rel in ("ops/compose/mgmt-host/docker-compose.yml",
                    "ops/compose/relay-health-standalone/docker-compose.public.yml"):
            text = (ROOT / rel).read_text().replace("GODEBUG=multipathtcp=0", "GODEBUG=multipathtcp=0,fips140=on")
            self.assertTrue(any(n == "traefik" for n, _, _ in overrides(text)), rel)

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
            "  other:\n"
            "    image: nginx\n"
            "    environment:\n"
            "      - GODEBUG=fips140=on\n"
            "volumes:\n"
            "  traefik:\n"
            "    environment:\n"
            "      - GODEBUG=fips140=on\n"
        )
        self.assertEqual([(n, v) for n, _, v in overrides(sample)], [("edge-traefik", "fips140=on")])


if __name__ == "__main__":
    unittest.main()

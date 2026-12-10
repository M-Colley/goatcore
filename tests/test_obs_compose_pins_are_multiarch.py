"""Every image the obs compose stack pins by digest is pinned at its multi-arch index.

A digest of one platform's manifest runs on that platform alone: an amd64 host
refuses an arm64 manifest ('image platform linux/arm64 does not match host
linux/amd64') when obs.yml brings the stack up. The index digest lets each host
pull its own platform's image. Reads the registries, so it skips without network.
"""

import json
import re
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "ops/compose/goat-obs/docker-compose.yml"
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
ACCEPT = ", ".join(sorted(INDEX_TYPES) + [
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


def pins():
    for m in re.finditer(r"^\s*image:\s*(\S+)@(sha256:[0-9a-f]{64})\s*$", COMPOSE.read_text(), re.M):
        ref, digest = m.group(1), m.group(2)
        name = ref.rsplit(":", 1)[0] if ":" in ref.split("/")[-1] else ref
        host, _, path = name.partition("/")
        if "." not in host:
            host, path = "registry-1.docker.io", name if "/" in name else f"library/{name}"
        yield host, path, digest


def get(url, headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
        return r.headers, r.read()


def media_type(host, path, digest):
    url = f"https://{host}/v2/{path}/manifests/{digest}"
    try:
        h, body = get(url, {"Accept": ACCEPT})
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        auth = e.headers.get("WWW-Authenticate", "")
        realm = re.search(r'realm="([^"]+)"', auth).group(1)
        service = re.search(r'service="([^"]+)"', auth)
        q = f"?scope=repository:{path}:pull" + (f"&service={service.group(1)}" if service else "")
        _, tok = get(realm + q, {})
        tok = json.loads(tok)
        h, body = get(url, {"Accept": ACCEPT, "Authorization": "Bearer " + (tok.get("token") or tok["access_token"])})
    return h.get("Content-Type", "").split(";")[0] or json.loads(body).get("mediaType", "")


class ObsComposePins(unittest.TestCase):
    def test_every_digest_pin_is_a_multi_arch_index(self):
        found = list(pins())
        self.assertTrue(found, f"no image@sha256 pins in {COMPOSE}")
        try:
            get("https://registry-1.docker.io/v2/", {})
        except urllib.error.HTTPError:
            pass
        except OSError as e:
            self.skipTest(f"no network to the registries: {e}")
        single = [f"{h}/{p}@{d}: {t}" for h, p, d in found if (t := media_type(h, p, d)) not in INDEX_TYPES]
        self.assertEqual(single, [], "pinned at one platform's manifest, not the index")


if __name__ == "__main__":
    unittest.main()

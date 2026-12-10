#!/usr/bin/env bash
# platform-admin-web-hub-probe.sh: on a running goatnet of two or more sites,
# show that the id console makes a platform admin only at the hub (ADR 1205
# D10, ops/goat-id-console/internal/handlers/platform_admin_hub.go), on the
# path a person uses: a browser session through oauth2-proxy, Hydra and Kratos.
#
# A PLATFORM-ADMIN of a goatnet built for the test signs in to each site's
# console and submits the invite form (POST /invites) pre-bound to
# PLATFORM-ADMIN. Checks, each printed PASS or FAIL:
#   model SITE        the away site's end-state model could be read (with SITE_NAME)
#   login <site>      the sign-in reached the console's invites page
#   web-site          away from the hub the form is refused with 403, naming the hub
#   web-hub           at the hub the same form mints the invite
# The invite minted at the hub lives one hour (ttl_hours=1) and is bound to no
# address.
#
# A sign-in that stops prints the URL and HTTP status where it stopped, so the
# first run on a new goatnet names the step to fix. A console that cannot be
# reached (no route, a certificate that does not verify) fails that site's login,
# and the next site is still probed.
#
# A joining site has an id console only once the goatnet opens a write class:
# join-node builds the admin surfaces its end-state model marks present with no
# gap (crates/goatbuilder/src/joinnode.rs, admin_surfaces). Given SITE_NAME and
# CHECKOUT, the probe reads that model first; with no console at the site it prints
# 'no console at <site> (write class closed)', sends the site nothing and goes on
# to the hub.
#
# Input: $SEED_FILE, lines of KEY=VALUE (no quotes, no export):
#   HUB_CONSOLE_URL=https://id.zagros-a.example.org      the hub's console
#   SITE_CONSOLE_URL=https://id.zagros-b.example.org     a console away from the hub
#   ADMIN_EMAIL=probe-admin@example.org                  a synthetic PLATFORM-ADMIN
#   ADMIN_PASSWORD=...                                   its password
#   ADMIN_TOTP_SECRET=...                                its TOTP secret, base32 (empty when it has none)
#   CA_FILE=/path/ca.pem                                 optional: the CA the sites' TLS chains to
#   SITE_NAME=zagros-b                                   optional: the away site, as join-node names it
#   CHECKOUT=/path/goatcore                              with SITE_NAME: the goatnet's checkout
#
# Exit 0 when every check passed, 1 when one failed, 2 on bad input.
set -uo pipefail

if [ -z "${SEED_FILE:-}" ] || [ ! -r "$SEED_FILE" ]; then
  echo "set SEED_FILE to a readable seed file (see the head of $0)" >&2
  exit 2
fi

exec python3 -I - "$SEED_FILE" <<'PY'
import base64, hashlib, hmac, html.parser, http.cookiejar, json, re, ssl, struct, sys, time
import subprocess, urllib.error, urllib.parse, urllib.request

seed = {}
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        seed[k.strip()] = v.strip()
need = ["HUB_CONSOLE_URL", "SITE_CONSOLE_URL", "ADMIN_EMAIL", "ADMIN_PASSWORD"]
missing = [k for k in need if not seed.get(k)]
if missing:
    print("seed file lacks: " + ", ".join(missing), file=sys.stderr)
    sys.exit(2)

ctx = ssl.create_default_context(cafile=seed.get("CA_FILE") or None)
failed = False


def result(ok, name, detail):
    global failed
    failed = failed or not ok
    print(("PASS " if ok else "FAIL ") + name + ": " + detail, flush=True)


def totp(secret, at=None):
    key = base64.b32decode(secret.replace(" ", "").upper() + "=" * (-len(secret) % 8))
    counter = int((at or time.time()) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return "%06d" % ((struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % 1000000)


class Forms(html.parser.HTMLParser):
    """Every <form>: its action, method and fields (hidden, checked boxes, the first submit)."""

    def __init__(self):
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append({"action": a.get("action") or "", "method": (a.get("method") or "get").lower(), "fields": [], "submit": None})
        elif tag in ("input", "button") and self.forms:
            f = self.forms[-1]
            kind = (a.get("type") or ("submit" if tag == "button" else "text")).lower()
            name = a.get("name")
            if kind == "submit":
                if f["submit"] is None and name:
                    f["submit"] = (name, a.get("value") or "")
            elif name and (kind == "hidden" or (kind == "checkbox" and "checked" in a)):
                f["fields"].append((name, a.get("value") or ""))


class Session:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), urllib.request.HTTPSHandler(context=ctx))

    def req(self, url, data=None, headers=None, method=None):
        """(status, final url, body text, headers); follows redirects for GET."""
        r = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with self.opener.open(r, timeout=30) as resp:
                return resp.status, resp.geturl(), resp.read().decode("utf-8", "replace"), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.geturl() or url, e.read().decode("utf-8", "replace"), e.headers

    def json_post(self, url, body):
        return self.req(url, json.dumps(body).encode(), {"Content-Type": "application/json", "Accept": "application/json"})

    def form_post(self, url, fields):
        return self.req(url, urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})


def kratos_flow(s, page_url):
    """The Kratos login flow a login-UI page shows, read through Kratos's own API."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(page_url).query)
    fid = (q.get("flow") or [""])[0]
    if not fid:
        return None
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(page_url))
    st, _, body, _ = s.req(base + "/self-service/login/flows?id=" + urllib.parse.quote(fid), headers={"Accept": "application/json"})
    if st != 200:
        return None
    return json.loads(body)


def csrf_of(flow):
    for n in flow.get("ui", {}).get("nodes", []):
        if n.get("attributes", {}).get("name") == "csrf_token":
            return n["attributes"].get("value", "")
    return ""


def has_node(flow, group):
    return any(n.get("group") == group for n in flow.get("ui", {}).get("nodes", []))


def after_kratos(s, st, body, url):
    """Follow where Kratos sends the browser after a JSON submit."""
    try:
        doc = json.loads(body)
    except ValueError:
        return st, url, body
    to = doc.get("redirect_browser_to") or ""
    for c in doc.get("continue_with") or []:
        to = to or c.get("redirect_browser_to") or ""
    if to:
        st, url, body, _ = s.req(to)
    return st, url, body


def sign_in(console):
    try:
        return sign_in_steps(console)
    except (urllib.error.URLError, ssl.SSLError, OSError) as e:
        return None, None, "%s could not be reached: %s" % (console, getattr(e, "reason", e))


def site_console():
    """Whether the away site has a console, as join-node decides it from the site's end-state
    model: (True, None), (False, None), or (None, why the model could not be read)."""
    site, co = seed.get("SITE_NAME"), seed.get("CHECKOUT")
    if not site:
        return True, None
    model = (co or ".") + "/ops/goatbuilder/endstate/endstate.py"
    try:
        out = subprocess.run([sys.executable, model, "model", site, "--root", co or "."], capture_output=True, text=True, timeout=120)
    except OSError as e:
        return None, "%s model %s: %s" % (model, site, e)
    if out.returncode != 0:
        return None, "%s model %s exit %d: %s" % (model, site, out.returncode, (out.stderr.strip().splitlines() or [""])[-1])
    try:
        c = json.loads(out.stdout)["services"].get("id-admin-console")
    except (ValueError, KeyError, AttributeError):
        return None, "%s model %s printed no services" % (model, site)
    return bool(c) and c.get("present") is True and not c.get("gap"), None


def sign_in_steps(console):
    """Sign in through oauth2-proxy -> Hydra -> the login UI and Kratos; returns (session, invites page) or a stop."""
    s = Session()
    target = console.rstrip("/") + "/invites"
    st, url, body, _ = s.req(target)
    for _ in range(8):
        if url.startswith(target) and st == 200 and 'name="csrf"' in body:
            return s, body, None
        flow = kratos_flow(s, url)
        if flow is not None and flow.get("ui", {}).get("action"):
            action, tok = flow["ui"]["action"], csrf_of(flow)
            step = "totp" if has_node(flow, "totp") and (flow.get("requested_aal") == "aal2" or not has_node(flow, "password")) else "password"
            if step == "totp":
                if not seed.get("ADMIN_TOTP_SECRET"):
                    return s, None, "Kratos asks for a TOTP code and the seed has no ADMIN_TOTP_SECRET (" + url + ")"
                st, raw_url, raw, _ = s.json_post(action, {"method": "totp", "totp_code": totp(seed["ADMIN_TOTP_SECRET"]), "csrf_token": tok})
            elif has_node(flow, "password"):
                st, raw_url, raw, _ = s.json_post(action, {"method": "password", "identifier": seed["ADMIN_EMAIL"],
                                                           "password": seed["ADMIN_PASSWORD"], "csrf_token": tok})
            else:
                return s, None, "the Kratos flow at " + url + " offers neither password nor totp"
            if st >= 400 and st != 422:
                try:
                    msgs = [m.get("text") for m in json.loads(raw).get("ui", {}).get("messages", [])]
                except ValueError:
                    msgs = []
                return s, None, "Kratos refused the %s step with %d at %s: %s" % (step, st, raw_url, msgs or raw[:200])
            st, url, body = after_kratos(s, st, raw, raw_url)
            continue
        forms = Forms()
        forms.feed(body)
        consent = [f for f in forms.forms if any(k in ("consent_challenge", "challenge") for k, _ in f["fields"])]
        if consent:
            f = consent[0]
            fields = list(f["fields"])
            if f["submit"]:
                fields.append(f["submit"])
            st, url, body, _ = s.form_post(urllib.parse.urljoin(url, f["action"] or url), fields)
            continue
        return s, None, "sign-in stopped at %s (HTTP %d): %s" % (url, st, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))[:200])
    return s, None, "sign-in went round more than 8 steps; last at " + url


def invite(s, console, page):
    tok = re.search(r'name="csrf" value="([^"]*)"', page).group(1)
    return s.form_post(console.rstrip("/") + "/invites", {"csrf": tok, "preset_groups": "PLATFORM-ADMIN", "ttl_hours": "1", "email": ""})


D10 = "a platform admin is made only at the goatnet's hub"
for where, console in (("SITE", seed["SITE_CONSOLE_URL"]), ("HUB", seed["HUB_CONSOLE_URL"])):
    if where == "SITE":
        has, why = site_console()
        if has is None:
            result(False, "model SITE", why)
            continue
        if not has:
            print("SKIP web-site: no console at %s (write class closed)" % seed["SITE_NAME"], flush=True)
            continue
    s, page, stop = sign_in(console)
    if stop:
        result(False, "login " + where, stop)
        continue
    result(True, "login " + where, "signed in to " + console)
    st, url, body, _ = invite(s, console, page)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).replace("&#39;", "'").replace("&amp;", "&")
    if where == "SITE":
        ok = st == 403 and D10 in text
        detail = "403: " + text[text.find("refused"):][:220] if ok else "expected 403 naming the hub, got %d: %s" % (st, text[:220])
        result(ok, "web-site", detail)
    else:
        ok = st == 200 and D10 not in text and "refused" not in text.lower()
        result(ok, "web-hub", ("%d: the hub minted a PLATFORM-ADMIN invite (ttl 1 h)" % st) if ok else "expected the invite minted, got %d: %s" % (st, text[:220]))

sys.exit(1 if failed else 0)
PY

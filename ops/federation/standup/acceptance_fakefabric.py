"""A two-sovereign fabric in one process, for testing acceptance.sh without hosts.

It stands in for what phase 14 talks to, over the same HTTP shapes:

  * two cores' zenoh REST surfaces (GET a key expression, PUT a value), each a store,
    with the two admin-space answers the persistence check reads (`@/*/router` and
    `@/*/router/subscriber/<key>`, in zenoh 1.9's shapes): the core's own store
    subscribes to `from/<other side>/**`, and a test may add a diagnostic session;
  * each side's republisher: a PUT under `release/<set>/...` on one core, when the
    agreement offers `<set>` from that side, lands on the other core as
    `from/<side>/<set>/...` (the link and both edges are folded into this step);
  * the round-trip responder on each core (ops/federation/roundtrip/responder.py);
  * three probe sessions across the link on THEIR side (agreed, forged, impersonate),
    each a REST surface whose PUTs our edge judges and records in an ACL trace file,
    in the line shapes zenoh 1.9 prints;
  * a `spire-server` stand-in for each side, backed by CAs made with openssl.

Every behavior can be broken on purpose (see `Faults`), so a test proves the script
fails when the fabric does, not only that it passes when the fabric works.

This is test code. It models the boundary the script checks, not zenoh.
"""
import base64
import fnmatch
import hashlib
import http.server
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse


def _match(expr, key):
    """Zenoh key-expression matching, enough for what the script asks: `*` within
    one chunk, `**` any number of chunks, including none."""
    e, k = expr.split("/"), key.split("/")

    def m(i, j):
        if i == len(e):
            return j == len(k)
        if e[i] == "**":
            return any(m(i + 1, n) for n in range(j, len(k) + 1))
        return j < len(k) and fnmatch.fnmatchcase(k[j], e[i]) and m(i + 1, j + 1)

    return m(0, 0)


def stamp(t=None):
    """A zenoh log line's timestamp, `2026-11-15T00:28:42.610781Z`, now unless given (epoch seconds)."""
    import datetime
    t = time.time() if t is None else t
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Faults:
    """Switches that break one part of the fabric."""

    def __init__(self):
        self.republisher_down = set()      # sides whose republisher lifts nothing
        self.lift_everything = set()       # sides whose republisher lifts unoffered sets
        self.edge_admits_ops = False       # our edge lets their ops/** writes through
        self.responder_down = set()        # sides with no round-trip responder
        self.mangle_inbound = False        # inbound samples arrive with other bytes
        self.trace_silent = False          # our edge logs no ACL decisions
        self.authorize_forged = False      # our edge authorizes the forged name
        self.stale = {}                    # side -> {key: value} present on a core before the run
        self.broken_get = set()            # sides whose REST surface answers every GET with HTTP 500
        self.answers_everything = {}       # side -> one value its REST surface returns for every GET
        self.no_storage = set()            # sides whose core has no store for the other side's wire name
        self.storage_interest_refused = set()  # sides whose store's subscription the edge refuses: a
        #                                    sample arrives there only beside a diagnostic subscriber
        self.diagnostic = {}               # side -> key expression a client session subscribes to there
        self.admin_closed = set()          # sides whose admin space answers nothing
        self.deny_from_other_session = False  # our edge logs the agreed probe's denials under
        #                                    another session's id (its own decisions are missing)
        self.trace_without_session = False # decision lines carry no session id
        self.silent_probes = set()         # probe kinds our edge records nothing for in this run
        self.existing_down = set()         # existing partners that no longer receive anything from us
        self.leak_to_existing = set()      # existing partners that receive every set we lift
        self.refuse_put = set()            # sides whose REST surface answers every PUT with HTTP 403
        self.drop_probes = {}              # side -> how many round-trip probes arriving there its edge
        #                                    drops first, as downsampling drops a sample inside its interval
        self.refuse_probe_put = set()      # sides whose core answers a PUT of a round-trip probe with 403
        self.probe_put_codes = {}          # side -> HTTP codes its core answers successive probe PUTs
        #                                    with (anything but 200 stages nothing); then 200
        self.drop_samples = {}             # side -> {key regex: n}: its edge drops the first n samples
        #                                    arriving there on a matching key, as downsampling does
        self.hang_get_after = {}           # side -> after this many probes it accepted, its core's
        #                                    REST GETs hang (a core under load) for 30 s
        self.svid_from_other_ca = set()    # sides whose spire-server mints a workload SVID the OTHER
        #                                    side's CA issued (a shared or swapped root)
        self.own_zid = {}                  # side -> {kind: zid} its own launcher reports instead
        self.own_dead = {}                 # side -> kinds whose own probe session's REST does not answer
        self.trace_clock_offset = {}       # side -> seconds its edge's clock is off (negative: behind)
        self.trace_stamp = None            # one fixed stamp for every trace line, in place of
        #                                    the edge's clock (the two-driver tests' old stamp)


class Core:
    def __init__(self, name):
        self.name = name
        self.zid = hashlib.sha256(name.encode()).hexdigest()[:32]
        self.store = {}
        self.lock = threading.Lock()

    def get(self, expr):
        with self.lock:
            # A value may be a function, called at the first read that matches it and
            # kept: a test's value that depends on when the runner reads it (a stamp
            # dated after the runner started, however slowly it started).
            for k, v in list(self.store.items()):
                if callable(v) and _match(expr, k):
                    self.store[k] = v()
            return [(k, v) for k, v in sorted(self.store.items()) if _match(expr, k)]


class Fabric:
    def __init__(self, agreement, us, tmp):
        self.ag = agreement
        self.us = us
        self.them = [p["sovereign_id"] for p in agreement["parties"] if p["sovereign_id"] != us][0]
        self.cores = {us: Core(us), self.them: Core(self.them)}
        self.faults = Faults()
        self.tmp = tmp
        self.trace_path = os.path.join(tmp, "edge-trace.log")
        open(self.trace_path, "w").close()
        # Each side's edge keeps its own ACL trace; a run as either side reads its own.
        self.trace_paths = {us: self.trace_path, self.them: os.path.join(tmp, "edge-trace-%s.log" % self.them)}
        open(self.trace_paths[self.them], "w").close()
        self.surfaces = {}
        self.servers = []
        self.zids = {"forged": "f" + "1" * 31, "impersonate": "f" + "2" * 31}
        self.diag_zid = "d" + "3" * 31
        self.agreed_zid = "a" * 32
        self.existing = {}                 # partner id -> (agreement, Core): peerings we already have
        self.probe_log = []                # (time, side, key): every round-trip probe a core accepted
        self.puts = []                     # (side, key, value) for every PUT on a core's REST surface

    # --- the agreement -------------------------------------------------------
    def offered(self, side):
        out = []
        for f in self.ag.get("flows", []):
            if f.get("from") == side:
                for r in f.get("release", []):
                    out.append(r[:-3] if r.endswith("/**") else r)
        return out

    def add_existing(self, agreement):
        """A peering this side already has, with its own partner core and responder."""
        pid = [p["sovereign_id"] for p in agreement["parties"] if p["sovereign_id"] != self.us][0]
        self.existing[pid] = (agreement, Core(pid))
        return pid

    @staticmethod
    def offered_in(agreement, side):
        out = []
        for f in agreement.get("flows", []):
            if f.get("from") == side:
                for r in f.get("release", []):
                    out.append(r[:-3] if r.endswith("/**") else r)
        return out

    def put_existing(self, key, value):
        """Our republisher for each existing peering lifts the sets that peering's
        agreement offers; that partner's responder acknowledges a round-trip probe
        under its first offered set, which its republisher lifts back to us."""
        for pid, (ag, core) in self.existing.items():
            stem = None
            for st in self.offered_in(ag, self.us):
                if key.startswith(st + "/"):
                    stem = st
            if stem is None and pid in self.faults.leak_to_existing:
                stem = "/".join(key.split("/")[:2])
            if stem is None or pid in self.faults.existing_down:
                continue
            wire = "from/%s/%s" % (self.us, key[len("release/"):])
            with core.lock:
                core.store[wire] = value
            m = re.fullmatch(r"from/%s/(?:.+/)?fedcheck/([^/]+)" % re.escape(self.us), wire)
            theirs = self.offered_in(ag, pid)
            if m and theirs:
                ack = json.dumps({"sha256": hashlib.sha256(value).hexdigest(), "observed_key": wire}).encode()
                back = "from/%s/%s/fedcheck-ack/%s" % (pid, theirs[0][len("release/"):], m.group(1))
                with self.cores[self.us].lock:
                    self.cores[self.us].store[back] = ack

    def other(self, side):
        return self.them if side == self.us else self.us

    # --- what a PUT on a core sets in motion -----------------------------------
    def put(self, side, key, value):
        # A core has no store on the staging name `release/**` (roles/goat-zenoh declares
        # none): a sample staged there goes to the republisher's subscription and is
        # never read back from the core that staged it.
        core = self.cores[side]
        if re.fullmatch(r"release/.+/fedcheck/[^/]+", key):
            self.probe_log.append((time.monotonic(), side, key))
        self.puts.append((side, key, value))
        if not key.startswith("release/"):
            with core.lock:
                core.store[key] = value
        if key.startswith("release/") and side == self.us and self.existing:
            self.put_existing(key, value)
        if key.startswith("release/") and side not in self.faults.republisher_down:
            stem = None
            for s in self.offered(side):
                if key.startswith(s + "/"):
                    stem = s
            if stem is None and side in self.faults.lift_everything:
                stem = "/".join(key.split("/")[:2])
            if stem is not None:
                wire = "from/%s/%s" % (side, key[len("release/"):])
                if side == self.them and self.faults.mangle_inbound:
                    value = value + b"-mangled"
                self.deliver(self.other(side), wire, value)
        # Their core writing outside any wire name: crosses only if our edge is broken.
        if side == self.them and key.startswith("ops/") and self.faults.edge_admits_ops:
            self.deliver(self.us, key, value)

    # --- who subscribes on a core ---------------------------------------------
    def paused(self, side):
        return os.path.exists(os.path.join(self.tmp, "paused-" + side))

    def subscribers(self, side):
        """(key expression, client ids) for every subscriber on `side`'s core."""
        core = self.cores[side]
        subs = []
        if side not in self.faults.no_storage:
            subs.append(("from/%s/**" % self.other(side), [core.zid]))
        if side in self.faults.diagnostic and not self.paused(side):
            subs.append((self.faults.diagnostic[side], [self.diag_zid]))
        return subs

    def admin(self, side, expr):
        core = self.cores[side]
        if side in self.faults.admin_closed:
            return []
        if expr == "@/*/router":
            return [{"key": "@/%s/router" % core.zid, "value": {"zid": core.zid}, "encoding": "application/json"}]
        prefix = "@/*/router/subscriber/"
        if expr.startswith(prefix):
            key = expr[len(prefix):]
            return [{"key": "@/%s/router/subscriber/%s" % (core.zid, ke),
                     "value": {"clients": clients, "peers": [], "routers": [core.zid]}, "encoding": "application/json"}
                    for ke, clients in self.subscribers(side) if _match(ke, key)]
        return []

    def deliver(self, side, key, value):
        # The store keeps a sample when its own subscription carries it, or when the
        # edge refuses that subscription but a diagnostic session's interest pulls the
        # sample across anyway (the defect the persistence check exists for).
        if re.fullmatch(r"from/%s/(?:.+/)?fedcheck/[^/]+" % re.escape(self.other(side)), key) \
                and self.faults.drop_probes.get(side, 0) > 0:
            self.faults.drop_probes[side] -= 1
            return
        for rx, n in self.faults.drop_samples.get(side, {}).items():
            if n > 0 and re.fullmatch(rx, key):
                self.faults.drop_samples[side][rx] = n - 1
                return
        store = side not in self.faults.no_storage
        interest = side not in self.faults.storage_interest_refused or any(
            _match(ke, key) for ke, clients in self.subscribers(side) if clients != [self.cores[side].zid])
        if store and interest:
            core = self.cores[side]
            with core.lock:
                core.store[key] = value
        self.respond(side, key, value)

    def respond(self, side, key, value):
        """The round-trip responder on `side`: a probe from the other side under its
        wire name is acknowledged under one of `side`'s offered sets."""
        if side in self.faults.responder_down:
            return
        sender = self.other(side)
        m = re.fullmatch(r"from/%s/(?:.+/)?fedcheck/([^/]+)" % re.escape(sender), key)
        if not m or not self.offered(side):
            return
        ack = json.dumps({"sha256": hashlib.sha256(value).hexdigest(), "observed_key": key}).encode()
        self.put(side, "%s/fedcheck-ack/%s" % (self.offered(side)[0], m.group(1)), ack)

    # --- the probe sessions on their side, judged by our edge -----------------
    def probe_put(self, which, key, value, edge=None):
        """A probe session holding the other side's identity writes `key`, judged by
        `edge`'s edge (ours unless named), which records the decision in its trace."""
        edge = edge or self.us
        sender = self.other(edge)
        lines = []
        if which == "agreed":
            zid, subject = self.agreed_zid, "peering-%s" % sender
            ok = key.startswith("from/%s/" % sender) and bool(self.offered(sender))
            if not ok and self.faults.deny_from_other_session:
                zid = "e" * 32
            # zenoh 1.9: `<zid> on Interface(..)+CertCommonName(..)+Transport(Tls)+<zid> is ...`
            who = "%s on Interface(eth0)+CertCommonName(%s)+Transport(Tls)+%s" % (zid, subject, zid)
            if self.faults.trace_without_session:
                who = "Interface(eth0)+CertCommonName(%s)" % subject
            lines.append("%s is %s to Put (ingress) on %s" % (who, "authorized" if ok else "unauthorized", key))
            if ok:
                self.deliver(edge, key, value)
        else:
            zid = self.zids[which]
            if which == "forged" and self.faults.authorize_forged:
                lines.append("%s on forged is authorized to Put (ingress) on %s" % (zid, key))
                self.deliver(edge, key, value)
            else:
                lines.append("ACL: peer %s did not match any configured ACL subject" % zid)
        if which in self.faults.silent_probes:
            lines = []
        if not self.faults.trace_silent:
            with open(self.trace_paths[edge], "a") as f:
                for line in lines:
                    f.write("%s INFO zenoh::net::routing::interceptor::access_control: %s\n"
                            % (self.faults.trace_stamp
                               or stamp(time.time() + self.faults.trace_clock_offset.get(edge, 0)), line))

    # --- serving ---------------------------------------------------------------
    def _handler(self, on_get, on_put, side=None):
        faults = self.faults
        fabric = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                after = faults.hang_get_after.get(side)
                if after is not None and sum(1 for _, s, _ in fabric.probe_log if s == side) >= after:
                    time.sleep(30)
                if side in faults.broken_get:
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                rows = on_get(self.path.lstrip("/"))
                if side in faults.answers_everything:
                    rows = [{"key": self.path.lstrip("/"), "encoding": "zenoh/bytes",
                             "value": base64.b64encode(faults.answers_everything[side]).decode()}]
                body = json.dumps(rows, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PUT(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n)
                codes = faults.probe_put_codes.get(side)
                if codes and "/fedcheck/" in self.path:
                    code = codes.pop(0)
                    if code != 200:
                        self.send_response(code)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                if side in faults.refuse_put or (side in faults.refuse_probe_put and "/fedcheck/" in self.path):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                on_put(self.path.lstrip("/"), body)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        return H

    def _serve(self, handler):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        return "http://127.0.0.1:%d" % srv.server_address[1]

    def _rows(self, side):
        def get(expr):
            expr = urllib.parse.unquote(expr)
            if expr.startswith("@/"):
                return self.admin(side, expr)
            return [{"key": k, "value": base64.b64encode(v).decode(), "encoding": "zenoh/bytes"}
                    for k, v in self.cores[side].get(expr)]
        return get

    def start(self):
        for side in (self.us, self.them):
            for k, v in self.faults.stale.get(side, {}).items():
                self.cores[side].store[k] = v
        env = {
            "FED_OURS_REST": self._serve(self._handler(self._rows(self.us), lambda k, v: self.put(self.us, k, v), self.us)),
            "FED_THEIRS_REST": self._serve(self._handler(self._rows(self.them), lambda k, v: self.put(self.them, k, v),
                                                         self.them)),
            "FED_EDGE_LOG_OURS": "cat '%s'" % self.trace_path,
            "FED_PROBE_FORGED_ZID": self.zids["forged"],
            "FED_PROBE_IMPERSONATE_ZID": self.zids["impersonate"],
            # The fabric answers round trips itself (respond()); a real responder.py
            # started by the run would outlive it.
            "FED_ACCEPTANCE_RESPONDER": "0",
        }
        for which, var in (("agreed", "FED_PROBE_THEIRS_REST"), ("forged", "FED_PROBE_FORGED_REST"),
                           ("impersonate", "FED_PROBE_IMPERSONATE_REST")):
            env[var] = self._serve(self._handler(lambda e: [], lambda k, v, w=which: self.probe_put(w, k, v)))
        env.update(self._spire())
        self.surfaces = {self.us: env["FED_OURS_REST"], self.them: env["FED_THEIRS_REST"]}
        self.probe_urls = {self.us: {w: env[v] for w, v in (("agreed", "FED_PROBE_THEIRS_REST"),
                                                               ("forged", "FED_PROBE_FORGED_REST"),
                                                               ("impersonate", "FED_PROBE_IMPERSONATE_REST"))}}
        self.probe_urls[self.them] = {
            w: self._serve(self._handler(lambda e: [], lambda k, v, w=w: self.probe_put(w, k, v, edge=self.them)))
            for w in ("agreed", "forged", "impersonate")}
        if self.existing:
            surfaces = []
            for pid, (ag, core) in self.existing.items():
                def rows(expr, core=core):
                    return [{"key": k, "value": base64.b64encode(v).decode(), "encoding": "zenoh/bytes"}
                            for k, v in core.get(urllib.parse.unquote(expr))]
                surfaces.append("%s=%s" % (pid, self._serve(self._handler(rows, lambda k, v: None))))
            env["FED_EXISTING_REST"] = ",".join(surfaces)
        return env

    def env_for(self, side):
        """What `side`'s own operator holds after start(): their core, their edge's
        trace, probes judged by their edge, and SPIRE commands. No counterparty surface."""
        d = os.path.join(self.tmp, "spire")
        return {
            "FED_OURS_REST": self.surfaces[side],
            "FED_EDGE_LOG_OURS": "cat '%s'" % self.trace_paths[side],
            "FED_PROBE_THEIRS_REST": self.probe_urls[side]["agreed"],
            "FED_PROBE_FORGED_REST": self.probe_urls[side]["forged"],
            "FED_PROBE_FORGED_ZID": self.zids["forged"],
            "FED_PROBE_IMPERSONATE_REST": self.probe_urls[side]["impersonate"],
            "FED_PROBE_IMPERSONATE_ZID": self.zids["impersonate"],
            "FED_SPIRE_OURS": os.path.join(d, "spire-" + side),
            "FED_SPIRE_THEIRS": os.path.join(d, "spire-" + self.other(side)),
            "FED_ACCEPTANCE_RESPONDER": "0",
        }

    def own_env(self, side):
        """What `side`'s operator holds with its own surfaces only (§6.4): its core, its
        edge's trace, a launcher for probe sessions holding ITS OWN identities, judged by
        the OTHER side's edge, and its own spire-server. Nothing of the partner's."""
        d = os.path.join(self.tmp, "spire")
        other = self.other(side)
        state = os.path.join(self.tmp, "launched-" + side)
        os.makedirs(state, exist_ok=True)
        path = os.path.join(self.tmp, "launcher-own-" + side)
        zid = {"agreed": self.agreed_zid, "forged": self.zids["forged"], "impersonate": self.zids["impersonate"]}
        zid.update(self.faults.own_zid.get(side, {}))
        dead = self.faults.own_dead.get(side, set())
        closed = None                      # a REST URL nothing listens on, for a dead session
        if dead:
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            closed = "http://127.0.0.1:%d" % s.getsockname()[1]
            s.close()
        with open(path, "w") as f:
            f.write("#!/bin/sh\nS='%s'\n" % state)
            f.write('case "$1" in\n  start)\n    case "$2" in\n')
            for k in ("agreed", "forged", "impersonate"):
                url = closed if k in dead else self.probe_urls[other][k]
                f.write('      %s) echo "REST=%s"; echo "ZID=%s" ;;\n' % (k, url, zid[k]))
            f.write('    esac\n    echo "HANDLE=$2-$3"; echo "$4" > "$S/$2-$3" ;;\n')
            f.write('  stop) rm -f "$S/$2" ;;\n  alive) test -f "$S/$2" ;;\nesac\n')
        os.chmod(path, 0o700)
        return {
            "FED_OURS_REST": self.surfaces[side],
            "FED_EDGE_LOG_OURS": "cat '%s'" % self.trace_paths[side],
            "FED_PROBE_LAUNCHER_OURS": path,
            "FED_SPIRE_OURS": os.path.join(d, "spire-" + side),
            "FED_ACCEPTANCE_RESPONDER": "0",
        }

    def stop(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    # --- spire-server stand-ins --------------------------------------------------
    def _spire(self):
        d = os.path.join(self.tmp, "spire")
        os.makedirs(d, exist_ok=True)

        def ossl(*args):
            subprocess.run(["openssl"] + list(args), check=True, capture_output=True)

        # The CAs and workload SVIDs are made once per fabric: start() runs once per side's
        # run, and a server's root does not change between two runs of one session.
        made = os.path.exists(os.path.join(d, "leaf-%s.pem" % self.them))
        for side in () if made else (self.us, self.them):
            ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                 "-keyout", os.path.join(d, side + "-ca.key"), "-out", os.path.join(d, side + "-ca.pem"),
                 "-days", "2", "-subj", "/CN=%s spire ca" % side,
                 "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        td = {p["sovereign_id"]: p["trust_domain"] for p in self.ag["parties"]}
        # One workload SVID per side, issued by that side's CA in its trust domain.
        for side in () if made else (self.us, self.them):
            ext = os.path.join(d, "leaf-%s.ext" % side)
            with open(ext, "w") as f:
                f.write("subjectAltName=URI:%s/federation-acceptance\n" % td[side])
            ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                 "-keyout", os.path.join(d, "leaf-%s.key" % side), "-out", os.path.join(d, "leaf-%s.csr" % side),
                 "-subj", "/CN=leaf")
            ossl("x509", "-req", "-in", os.path.join(d, "leaf-%s.csr" % side), "-CA", os.path.join(d, side + "-ca.pem"),
                 "-CAkey", os.path.join(d, side + "-ca.key"), "-CAcreateserial", "-days", "1",
                 "-extfile", ext, "-out", os.path.join(d, "leaf-%s.pem" % side))
        env = {}
        for side, var in ((self.us, "FED_SPIRE_OURS"), (self.them, "FED_SPIRE_THEIRS")):
            script = os.path.join(d, "spire-" + side)
            other = self.other(side)
            minted = other if side in self.faults.svid_from_other_ca else side
            with open(script, "w") as f:
                f.write("""#!/bin/sh
case "$1 $2" in
  "federation refresh") exit 0 ;;
  "bundle list") cat '%(d)s/%(other)s-ca.pem' ;;
  "bundle show") cat '%(d)s/%(side)s-ca.pem' ;;
  "x509 mint") cat '%(d)s/leaf-%(minted)s.pem' '%(d)s/leaf-%(minted)s.key' ;;
  *) echo "fake spire-server: $*" >&2; exit 1 ;;
esac
""" % {"d": d, "other": other, "side": side, "minted": minted})
            os.chmod(script, 0o700)
            env[var] = script
        return env


def agreement(us="xaa", them="xab", ours=("release/all/**", "release/%(them)s/**"),
              theirs=("release/all/**", "release/%(us)s/**")):
    """A two-party agreement in the shape `goat federate compose` writes."""
    names = {"us": us, "them": them}

    def flow(frm, to, release):
        return {"from": frm, "to": to, "publish_under": "from/%s/**" % frm,
                "release": [r % names for r in release],
                "envelope": {"hz": 100, "bytes_per_message": 1048576, "distinct_keys": 5000}}

    flows = []
    if ours:
        flows.append(flow(us, them, ours))
    if theirs:
        flows.append(flow(them, us, theirs))
    return {
        "spec": "federation-agreement/v1",
        "expires": "2026-12-01",
        "flows": flows,
        "parties": [
            {"sovereign_id": s, "trust_domain": "spiffe://%s.example" % s, "peering_cn": "fed.%s.01" % s,
             "ca_fingerprint": "sha256:" + "0" * 64, "fabric_fips_image": True}
            for s in (us, them)
        ],
        "transport": {"kind": "wireguard", "link_subnet": "100.127.250.0/31"},
    }

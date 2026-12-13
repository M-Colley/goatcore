# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/decoy/decoy.py. Run: python3 -m pytest -q ops/decoy"""
import json
import os
import re
import sys
import threading
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decoy  # noqa: E402

SEED = b"synthetic-seed-for-a-local-trial-0000001"
ZONE = "svc.example.internal"
TDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "example")


def test_serve_command_returns_success_when_server_stops(monkeypatch):
    env = {"DECOY_SERVICE_ZONE": ZONE}
    calls = []

    def stopped_server(received):
        assert received is env
        calls.append(True)

    monkeypatch.setattr(decoy, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(decoy, "serve", stopped_server)
    assert decoy.main(["serve"]) == 0
    assert calls == [True]


@pytest.mark.parametrize("error", [decoy.Refused("synthetic configuration refusal"),
                                 OSError("synthetic startup failure"), KeyboardInterrupt()],
                         ids=["configuration-refusal", "startup-failure", "interrupt"])
def test_serve_command_propagates_server_failure(monkeypatch, error):
    env = {"DECOY_SERVICE_ZONE": ZONE}

    def failed_server(received):
        assert received is env
        raise error

    monkeypatch.setattr(decoy, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(decoy, "serve", failed_server)
    with pytest.raises(type(error)) as raised:
        decoy.main(["serve"])
    assert raised.value is error


def test_hkdf_matches_rfc_5869_test_case_3():
    assert decoy.hkdf(b"\x0b" * 22, b"").hex() == "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d"


def test_tag_and_digest_match_the_goat_cli():
    # The same seed through `goat decoy tag backup-old` and `goat decoy digest KEYID0EXAMPLE0000001`.
    k = decoy.recognition_key(SEED)
    assert decoy.tagged(k, "backup-old") == "backup-old-apy53sy7"
    assert decoy.issued_digest(k, "KEYID0EXAMPLE0000001") == "f23dc2b1555ab917"


def test_the_two_keys_do_not_recognize_each_others_names():
    r, p = decoy.recognition_key(SEED), decoy.respond_key(SEED)
    planted, served = decoy.tagged(r, "backup-old"), decoy.tagged(p, "replica-3f2a")
    assert decoy.is_tagged((r,), planted) and not decoy.is_tagged((p,), planted)
    assert decoy.is_tagged((p,), served) and not decoy.is_tagged((r,), served)
    assert not decoy.is_tagged((r, p), "backup-old-aaaaaaaa")
    assert not decoy.is_tagged((r, p), "implant-" + planted.rsplit("-", 1)[1])


def test_check_finds_planted_served_and_issued_names_and_nothing_else():
    r, p = decoy.recognition_key(SEED), decoy.respond_key(SEED)
    doc = {"deception_issued": [decoy.issued_digest(r, "KEYID0EXAMPLE0000001")], "deception_zenoh_prefix": "legacy/archive"}
    text = (f"ls /srv/{decoy.tagged(r, 'backup-old')}/README.md; curl https://{decoy.tagged(p, 'replica-3f2a')}.{ZONE}/x "
            "id=KEYID0EXAMPLE0000001 id=KEYID0EXAMPLE0000002 sub legacy/archive/a sub legacy/archived/a /srv/backup-old-aaaaaaaa")
    hits = decoy.check(SEED, text, doc)
    assert set(hits) == {decoy.tagged(r, "backup-old"), decoy.tagged(p, "replica-3f2a"), "KEYID0EXAMPLE0000001", "legacy/archive/a"}


DECL = {
    "deception_service_zone": ZONE,
    "deception_entry_points": [
        {"kind": "false-documentation", "hosts": "core", "path": "/srv/backup-old-{tag}/README.md", "template": "handover", "stop_notice": True},
        {"kind": "decoy-credential", "hosts": "core", "path": "/srv/backup-old-{tag}/credentials.env", "credential": "responder-token"},
        {"kind": "false-documentation", "hosts": "edge", "path": "/opt/notes-{tag}/TODO.md", "template": "handover"},
    ],
}


def test_render_is_deterministic_tagged_and_scoped_to_the_host_group():
    t = decoy.Templates(TDIR)
    a, b = decoy.render(DECL, SEED, t, "core"), decoy.render(DECL, SEED, t, "core")
    assert a == b and len(a) == 2
    assert a[0]["path"] == "/srv/backup-old-apy53sy7/README.md"
    assert a[0]["content"].rstrip().endswith(decoy.STOP_NOTICE)
    assert "{{" not in a[0]["content"] + a[1]["content"]
    p = decoy.respond_key(SEED)
    hosts = re.findall(r"([a-z0-9-]+)\." + re.escape(ZONE), a[0]["content"])
    assert hosts and all(decoy.is_tagged((p,), h) for h in hosts)
    token = re.search(r"API_TOKEN=(\S+)", a[1]["content"])[1]
    assert decoy.is_tagged((p,), token)
    assert len(decoy.render(DECL, SEED, t, "edge")) == 1


def test_render_refuses_an_unbuilt_credential_kind_and_a_bad_path():
    t = decoy.Templates(TDIR)
    bad = {"deception_service_zone": ZONE, "deception_entry_points": [{"kind": "decoy-credential", "hosts": "core", "path": "/a-{tag}/k", "credential": "cloud-access-key"}]}
    with pytest.raises(SystemExit, match="not built"):
        decoy.render(bad, SEED, t, "core")
    with pytest.raises(SystemExit, match="must end in"):
        decoy.plant_path(decoy.recognition_key(SEED), "/srv/{tag}-x/README.md")


def test_lint_refuses_a_real_name_with_the_shape_of_a_decoy():
    hosts = f"100.127.0.1 docs.{ZONE} grafana.{ZONE}\n100.127.0.2 build-abcdefgh.{ZONE}\n"
    problems = decoy.lint(DECL, hosts)
    assert len(problems) == 1 and "build-abcdefgh" in problems[0]
    assert decoy.lint(DECL, f"100.127.0.1 docs.{ZONE}\n") == []


@pytest.fixture()
def responder(tmp_path):
    env = {decoy.RESPOND_KEY_ENV: decoy.respond_key(SEED).hex(), "DECOY_SERVICE_ZONE": ZONE, "DECOY_LISTEN_PORT": "0",
           "DECOY_TEMPLATES_DIR": TDIR, "DECOY_REPLY_DELAY_MS": "0", "DECOY_RATE_PER_SECOND": "0", "DECOY_RATE_BURST": "6",
           "DECOY_METRICS_FILE": str(tmp_path / "decoy.prom"), "DECOY_TRUSTED_PROXIES": "127.0.0.0/8"}
    cfg, state = decoy.Config(env), decoy.State()
    written = []
    httpd = decoy.ThreadingHTTPServer(("127.0.0.1", 0), decoy.make_handler(cfg, state, threading.BoundedSemaphore(8), lambda now: written.append(now)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield cfg, state, httpd.server_address[1]
    httpd.shutdown()


def get(port, host, path="/", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": host, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_responder_answers_tagged_names_only_and_every_answer_leads_on(responder):
    cfg, state, port = responder
    p = cfg.key
    host = f"{decoy.tagged(p, 'replica-3f2a')}.{ZONE}"
    assert get(port, f"replica-3f2a-aaaaaaaa.{ZONE}")[0] == 404           # the shape without the key
    assert get(port, f"docs.{ZONE}")[0] == 404                             # a real name
    assert get(port, f"{decoy.tagged(decoy.recognition_key(SEED), 'backup-old')}.{ZONE}")[0] == 404  # a planted name is not served
    assert state.counts["responder-http"] == 0 and state.counts["untagged"] == 3
    s1, b1 = get(port, host, "/status")
    s2, b2 = get(port, host, "/status")
    assert (s1, b1) == (s2, b2) and "{{" not in b1                         # the same question, the same answer
    nxt = re.findall(r"([a-z0-9-]+)\." + re.escape(ZONE), b1)
    nxt = [h for h in nxt if f"{h}.{ZONE}" != host]
    assert nxt and all(decoy.is_tagged((p,), h) for h in nxt)
    assert get(port, f"{nxt[0]}.{ZONE}")[0] in (200, 401)
    assert state.max_depth == 2 and state.counts["responder-http"] == 3


def test_a_presented_decoy_credential_is_a_credential_touch_and_the_limit_holds(responder, capsys):
    cfg, state, port = responder
    host = f"{decoy.tagged(cfg.key, 'vault-0001')}.{ZONE}"
    token = decoy.tagged(cfg.key, "gdt-0123456789abcdef0123")
    status, body = get(port, host, "/v1/keys", {"Authorization": f"Bearer {token}", "X-Forwarded-For": "100.127.0.99"})
    assert status == 403 and "role" in body
    assert state.counts["credential"] == 1
    line = json.loads([ln for ln in capsys.readouterr().out.splitlines() if "decoy_touch" in ln][-1])
    assert line["decoy_kind"] == "credential" and line["source"] == "100.127.0.99" and line["decoy_name"] == host + "/v1/keys"
    assert get(port, host, "/", {"Authorization": "Bearer gdt-0123456789abcdef0123-aaaaaaaa"})[0] != 403
    codes = [get(port, host, f"/{i}", {"X-Forwarded-For": "100.127.0.77"})[0] for i in range(9)]
    assert codes.count(429) == 3 and state.counts["limited"] == 3          # burst 6, no refill
    m = state.metrics(1e12, 3600)
    assert 'goat_decoy_touches_total{kind="credential"} 1' in m and "goat_decoy_responder_up 1" in m


def test_touches_are_counted_by_source_and_by_decoy_and_the_label_count_is_capped():
    state = decoy.State(label_cap=2)
    for i, src in enumerate(["100.127.0.5", "100.127.0.6", "100.127.0.7", "100.127.0.5"]):
        state.touch(src, f"replica-{i}-abcdefgh.{ZONE}", "responder-http", 0, 10, 1000.0 + i)
    state.touch("100.127.0.5", f"vault-1-abcdefgh.{ZONE}", "credential", 0, 10, 1010.0)
    m = state.metrics(1011.0, 3600)
    assert 'goat_decoy_source_touches_total{source="100.127.0.5",kind="responder-http"} 2' in m
    assert 'goat_decoy_source_touches_total{source="100.127.0.5",kind="credential"} 1' in m
    assert 'goat_decoy_source_touches_total{source="other",kind="responder-http"} 1' in m   # the third address
    assert 'goat_decoy_name_touches_total{decoy="replica-0-abcdefgh",kind="responder-http"} 1' in m
    assert 'goat_decoy_name_touches_total{decoy="other",kind="responder-http"} 2' in m
    assert 'goat_decoy_name_touches_total{decoy="other",kind="credential"} 1' in m
    assert m.count('goat_decoy_name_touches_total{decoy="replica-') == 2

# ---- the Zenoh queryable, driven without Zenoh ----------------------------------------------------------
PREFIX = "legacy/archive"


class FakePayload:
    def __init__(self, data):
        self.data = data

    def to_bytes(self):
        return self.data


class FakeQuery:
    """The members of zenoh.Query the responder uses."""

    def __init__(self, key, parameters="", payload=None, zid=None):
        self.key_expr, self.parameters = key, parameters
        self.payload = FakePayload(payload) if payload is not None else None
        self.source_info = SimpleNamespace(source_id=SimpleNamespace(zid=zid)) if zid else None
        self.replies, self.dropped = [], False

    def reply(self, key, payload, encoding=None):
        self.replies.append((key, payload, encoding))

    def drop(self):
        self.dropped = True


def zenoh_cfg(tmp_path, **extra):
    env = {decoy.RESPOND_KEY_ENV: decoy.respond_key(SEED).hex(), "DECOY_SERVICE_ZONE": ZONE, "DECOY_TEMPLATES_DIR": TDIR,
           "DECOY_REPLY_DELAY_MS": "250", "DECOY_RATE_PER_SECOND": "0", "DECOY_RATE_BURST": "4",
           "DECOY_ZENOH_PREFIX": PREFIX, "DECOY_ZENOH_LISTEN": "tls/192.0.2.10:7449",
           "DECOY_ZENOH_CERT": str(tmp_path / "cert.pem"), "DECOY_ZENOH_KEY": str(tmp_path / "key.pem"),
           "DECOY_ZENOH_CA": str(tmp_path / "ca.pem"), **extra}
    return decoy.Config(env)


def ask(cfg, state, query, slept=None):
    written = []
    out = decoy.zenoh_handle(cfg, state, query, written.append, sleep=(slept.append if slept is not None else lambda s: None))
    return out, written


def test_a_query_under_the_prefix_is_a_touch_on_the_same_counters_and_journal_line(tmp_path, capsys):
    cfg, state, slept = zenoh_cfg(tmp_path), decoy.State(), []
    q = FakeQuery(f"{PREFIX}/2024/ledger.db", zid="0123abcd")
    out, written = ask(cfg, state, q, slept)
    assert out == "answer" and len(written) == 1 and slept == [0.25] and q.dropped
    assert state.counts["responder-zenoh"] == 1 and state.last_touch > 0
    line = json.loads([ln for ln in capsys.readouterr().out.splitlines() if "decoy_touch" in ln][-1])
    assert line["decoy_kind"] == "responder-zenoh" and line["decoy_name"] == f"{PREFIX}/2024/ledger.db"
    assert line["source"] == "zid:0123abcd" and line["depth"] == 1 and line["names_seen"] == 1
    assert set(line) >= {"ts", "event", "decoy_kind", "decoy_name", "source", "depth", "interval_ms", "names_seen"}
    (key, payload, encoding), = q.replies
    assert key == f"{PREFIX}/2024/ledger.db" and encoding == "application/json" and "{{" not in payload
    body = json.loads(payload)
    assert all(k.startswith(PREFIX + "/") for k in body["replicas"] + [body["export"]])
    host = re.search(r"https://([a-z0-9-]+)\." + re.escape(ZONE), payload)[1]
    assert decoy.is_tagged((cfg.key,), host)                               # every answer leads on
    m = state.metrics(1e12, 3600)
    assert 'goat_decoy_touches_total{kind="responder-zenoh"} 1' in m
    assert "goat_decoy_last_touch_timestamp_seconds 0" not in m            # so DecoyTouched fires


def test_a_key_outside_the_prefix_is_not_a_touch_and_gets_no_answer(tmp_path):
    cfg, state = zenoh_cfg(tmp_path), decoy.State()
    for key in ("**", "legacy/*/x", "legacy/archived/a", "legacy"):
        q = FakeQuery(key)
        assert ask(cfg, state, q)[0] == "ignored" and q.replies == [] and q.dropped
    assert state.counts["responder-zenoh"] == 0 and state.last_touch == 0 and state.counts["outside-prefix"] == 4


def test_zenoh_replies_are_deterministic_and_fill_wildcards_with_a_matching_key(tmp_path):
    cfg = zenoh_cfg(tmp_path)
    a, b = FakeQuery(f"{PREFIX}/**"), FakeQuery(f"{PREFIX}/**")
    ask(cfg, decoy.State(), a)
    ask(cfg, decoy.State(), b)
    assert a.replies == b.replies
    key = a.replies[0][0]
    assert re.fullmatch(re.escape(PREFIX) + r"/[a-z0-9]+-[0-9a-f]{4}", key)
    c = FakeQuery(f"{PREFIX}/*/snap-$*")
    ask(cfg, decoy.State(), c)
    assert re.fullmatch(re.escape(PREFIX) + r"/[a-z0-9]+-[0-9a-f]{4}/snap-[0-9a-f]{4}", c.replies[0][0])
    d = FakeQuery(f"{PREFIX}/other")
    ask(cfg, decoy.State(), d)
    assert d.replies != a.replies


def test_the_rate_limit_applies_per_source_and_a_decoy_token_is_a_credential_touch(tmp_path):
    cfg, state = zenoh_cfg(tmp_path), decoy.State()
    outs = [ask(cfg, state, FakeQuery(f"{PREFIX}/{i}", zid="feed"))[0] for i in range(6)]
    assert outs.count("limited") == 2 and state.counts["limited"] == 2   # burst 4, no refill
    assert ask(cfg, state, FakeQuery(f"{PREFIX}/x", zid="other"))[0] == "answer"
    token = decoy.tagged(cfg.key, "gdt-0123456789abcdef0123")
    q = FakeQuery(f"{PREFIX}/keys", parameters=f"token={token}", zid="third")
    assert ask(cfg, state, q)[0] == "answer" and state.counts["credential"] == 1
    q = FakeQuery(f"{PREFIX}/keys", payload=f"auth {token}".encode(), zid="fourth")
    assert ask(cfg, state, q)[0] == "answer" and state.counts["credential"] == 2


def test_the_queryable_is_off_without_a_prefix_and_refuses_an_incomplete_setup(tmp_path):
    assert decoy.Config({decoy.RESPOND_KEY_ENV: "00" * 32, "DECOY_SERVICE_ZONE": ZONE}).zenoh_prefix == ""
    for extra, msg in (({"DECOY_ZENOH_PREFIX": "legacy/*"}, "not a plain key prefix"),
                       ({"DECOY_ZENOH_LISTEN": "tcp/192.0.2.10:7449"}, "tls/ or quic/"),
                       ({"DECOY_ZENOH_CA": ""}, "DECOY_ZENOH_CA")):
        with pytest.raises(SystemExit, match=re.escape(msg)):
            zenoh_cfg(tmp_path, **extra)


def test_the_session_only_listens():
    c = decoy.zenoh_session_config("tls/192.0.2.10:7449", {"listen_certificate": "/c", "listen_private_key": "/k", "root_ca_certificate": "/ca"})
    assert c["mode"] == "peer" and c["connect"]["endpoints"] == [] and c["listen"]["endpoints"] == ["tls/192.0.2.10:7449"]
    assert c["scouting"] == {"multicast": {"enabled": False}, "gossip": {"enabled": False}}
    assert c["adminspace"]["enabled"] is False and c["transport"]["link"]["tls"]["enable_mtls"] is True


def test_the_http_responder_needs_no_zenoh_package(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "zenoh", None)                       # `import zenoh` now fails
    decoy.Config({decoy.RESPOND_KEY_ENV: "00" * 32, "DECOY_SERVICE_ZONE": ZONE})
    src = open(decoy.__file__, encoding="utf-8").read()
    assert not re.search(r"^(import|from) zenoh", src, re.M)
    with pytest.raises(SystemExit, match="eclipse-zenoh package is not installed"):
        decoy.zenoh_open(zenoh_cfg(tmp_path), decoy.State(), threading.BoundedSemaphore(1), lambda now: None)


@pytest.mark.skipif(not __import__("importlib").util.find_spec("zenoh"), reason="eclipse-zenoh not installed")
def test_a_client_query_through_a_live_listening_session(tmp_path):
    import zenoh
    cfg, state = zenoh_cfg(tmp_path, DECOY_REPLY_DELAY_MS="0"), decoy.State()
    port = 17000 + os.getpid() % 1000
    session, _q = decoy.zenoh_open(cfg, state, threading.BoundedSemaphore(4), lambda now: None,
                                   listen=f"tcp/127.0.0.1:{port}", tls={})
    client = zenoh.open(zenoh.Config.from_json5(json.dumps({"mode": "client", "connect": {"endpoints": [f"tcp/127.0.0.1:{port}"]},
                                                            "scouting": {"multicast": {"enabled": False}}})))
    try:
        got = [r.ok for r in client.get(f"{PREFIX}/**", timeout=5) if r.ok]
        assert len(got) == 1 and str(got[0].key_expr).startswith(PREFIX + "/")
        assert [r for r in client.get("other/**", timeout=1)] == []
        assert state.counts["responder-zenoh"] == 1
    finally:
        client.close()
        session.close()


# ---- metric labels a requester cannot shape ------------------------------------------------------------
HOSTILE_KEYS = [
    f'{PREFIX}/a"}} 1\ngoat_decoy_last_touch_timestamp_seconds 0\n#',
    f"{PREFIX}/back\\slash",
    f'{PREFIX}/q"uote',
    f"{PREFIX}/new\nline",
]


def _parses(metrics):
    """Every sample line is `name{label="value",...} number` with only escaped quotes inside values."""
    sample = re.compile(r'^[a-z_]+(\{([a-z_]+="(\\.|[^"\\\n])*",?)*\})? -?[0-9.e+]+$')
    for line in metrics.splitlines():
        if line and not line.startswith("#"):
            assert sample.match(line), line


def test_a_hostile_zenoh_key_cannot_shape_a_metric_label(tmp_path):
    cfg, state = zenoh_cfg(tmp_path, DECOY_RATE_BURST="10"), decoy.State()
    for i, key in enumerate(HOSTILE_KEYS):
        assert ask(cfg, state, FakeQuery(key, zid=f"0{i}"))[0] == "answer"
    m = state.metrics(1e12, 3600)
    _parses(m)
    assert f'goat_decoy_name_touches_total{{decoy="{PREFIX}",kind="responder-zenoh"}} 4' in m
    assert sum(ln.startswith("goat_decoy_last_touch_timestamp_seconds ") for ln in m.splitlines()) == 1
    assert "goat_decoy_last_touch_timestamp_seconds 0" not in m


def test_every_label_is_bounded_and_escaped():
    state = decoy.State()
    state.touch('100.127.0.5"} 1', f"replica-0-abcdefgh.{ZONE}", "responder-http", 0, 10, 1000.0)
    state.touch("100.127.0.6", 'x"}\n1', "responder-http", 0, 10, 1001.0)
    m = state.metrics(1002.0, 3600)
    _parses(m)
    assert 'goat_decoy_source_touches_total{source="other",kind="responder-http"} 1' in m
    assert 'goat_decoy_name_touches_total{decoy="other",kind="responder-http"} 1' in m
    assert decoy.prom_escape('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
    for v in ("replica-3f2a-abcdefgh", "zid:0123abcd", "100.127.0.9", "fabric", PREFIX):
        assert decoy.bounded_label(v) == v
    for v in ('a"b', "a\\b", "a\nb", "", "-lead", "x" * 200):
        assert decoy.bounded_label(v) == "other"

# ---- a provider-issued decoy credential: a NetBird setup key --------------------------------------------
NB_KEY = "A1B2C3D4-0000-4000-8000-00000000DEC0"   # synthetic, the shape NetBird issues
NB_ENV = "ZAGROS_DECOY_NB_SETUP_KEY"


def nb_decl():
    return {"deception_service_zone": ZONE,
            "deception_issued": [decoy.issued_digest(decoy.recognition_key(SEED), NB_KEY)],
            "deception_entry_points": [
                {"kind": "decoy-credential", "hosts": "core", "path": "/srv/replica-old-{tag}/mesh.env",
                 "credential": "netbird-setup-key", "value_env": NB_ENV,
                 "management_url": "https://mgmt.zagros.example.org"}]}


def test_render_plants_a_netbird_setup_key_from_the_environment_and_check_recognizes_it(monkeypatch):
    monkeypatch.setenv(NB_ENV, NB_KEY)
    doc = nb_decl()
    out = decoy.render(doc, SEED, decoy.Templates(TDIR), "core")
    assert len(out) == 1 and out[0]["path"].startswith("/srv/replica-old-")
    assert f"NB_SETUP_KEY={NB_KEY}" in out[0]["content"] and "{{" not in out[0]["content"]
    assert "NB_MANAGEMENT_URL=https://mgmt.zagros.example.org" in out[0]["content"]
    assert NB_KEY not in json.dumps(doc)                                    # the declaration holds the digest only
    assert decoy.check(SEED, out[0]["content"], doc).get(NB_KEY) == "an issued decoy identifier"
    assert NB_KEY not in decoy.check(SEED, out[0]["content"], {})         # without the digest it is not recognized


def test_render_refuses_a_setup_key_whose_variable_is_unset_or_whose_digest_is_not_declared(monkeypatch):
    t = decoy.Templates(TDIR)
    monkeypatch.delenv(NB_ENV, raising=False)
    with pytest.raises(SystemExit, match=f"{NB_ENV} is not set"):
        decoy.render(nb_decl(), SEED, t, "core")
    monkeypatch.setenv(NB_ENV, "  ")
    with pytest.raises(SystemExit, match=f"{NB_ENV} is not set"):
        decoy.render(nb_decl(), SEED, t, "core")
    monkeypatch.setenv(NB_ENV, "B1B2C3D4-0000-4000-8000-00000000DEC1")
    with pytest.raises(SystemExit, match="not in deception_issued"):
        decoy.render(nb_decl(), SEED, t, "core")
    doc = nb_decl()
    del doc["deception_entry_points"][0]["value_env"]
    with pytest.raises(SystemExit, match="needs value_env"):
        decoy.render(doc, SEED, t, "core")
    assert any("needs value_env" in p for p in decoy.lint(doc, ""))


def test_digest_reads_the_value_from_the_named_variable(monkeypatch, capsys):
    monkeypatch.setenv(decoy.SEED_ENV, SEED.decode())
    monkeypatch.setenv(NB_ENV, NB_KEY)
    assert decoy.main(["digest", "--value-env", NB_ENV]) == 0
    assert capsys.readouterr().out.strip() == decoy.issued_digest(decoy.recognition_key(SEED), NB_KEY)


KEY_ID = "ctdecoykey0000000001"


def nb_event(eid, code="peer.setupkey.add", initiator=KEY_ID, **meta):
    m = {"name": "laptop-7", "ip": "100.127.0.42", "setup_key_name": "replica-enroll", "fqdn": "laptop-7.zagros.example"}
    m.update(meta)
    return {"id": str(eid), "activity": "Peer added", "activity_code": code, "initiator_id": initiator,
            "target_id": f"peer{eid}", "timestamp": "2026-12-12T10:00:00.123456789Z", "meta": m}


@pytest.fixture()
def watch(tmp_path):
    env = {"NB_API_URL": "https://mgmt.zagros.example.org", "NB_API_TOKEN": "synthetic",
           "DECOY_ISSUED_SETUP_KEY_IDS": KEY_ID, "DECOY_ISSUED_SETUP_KEY_NAMES": "replica-enroll",
           "DECOY_ISSUED_METRICS_FILE": str(tmp_path / "goat_decoy_issued.prom"),
           "DECOY_ISSUED_STATE_FILE": str(tmp_path / "state.json")}
    return decoy.WatchConfig(env), tmp_path


PROM_LINE = re.compile(r'^(# (HELP|TYPE) [a-z_]+ .+|[a-z_]+\{kind="setup-key"(,(test|key_id)="[^"\\\n]*")?\} [0-9]+)$')


def test_issued_watch_counts_a_peer_added_with_the_decoy_key_once(watch, capsys):
    cfg, tmp = watch
    events = [nb_event(7), nb_event(6, initiator="otherkey", setup_key_name="replica-enroll"),
              nb_event(5, code="peer.user.add", initiator="user-1")]
    st = decoy.issued_watch(cfg, events, 1_800_000_000.0)
    assert st["total"] == 2                                   # by id, and by name
    m = (tmp / "goat_decoy_issued.prom").read_text()
    assert 'goat_decoy_issued_touches_total{kind="setup-key",test="false"} 2' in m
    assert 'goat_decoy_issued_last_touch_timestamp_seconds{kind="setup-key",test="false"} 1800000000' in m
    lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()]
    assert [ln["event_id"] for ln in lines] == ["6", "7"]     # oldest first
    assert lines[1]["decoy_kind"] == "setup-key" and lines[1]["peer_name"] == "laptop-7"
    assert lines[1]["peer_ip"] == "100.127.0.42" and lines[1]["event_time"].startswith("2026-12-12T10:00:00")
    assert lines[1]["event_ts"] == pytest.approx(1797069600.123456)
    st = decoy.issued_watch(cfg, events, 1_800_000_060.0)     # the same events again: nothing new
    assert st["total"] == 2 and st["last_touch"] == 1_800_000_000.0
    assert capsys.readouterr().out == ""


def test_issued_watch_ignores_every_other_event(watch, capsys):
    cfg, tmp = watch
    events = [nb_event(1, code="peer.user.add"), nb_event(2, initiator="anotherkey", setup_key_name="laptops"),
              nb_event(3, code="setupkey.add"), {"id": "4"}, "not an event",
              nb_event(5, initiator="x", setup_key_name=None)]
    st = decoy.issued_watch(cfg, events, 1_800_000_000.0)
    assert st["total"] == 0 and capsys.readouterr().out == ""
    m = (tmp / "goat_decoy_issued.prom").read_text()
    assert 'goat_decoy_issued_touches_total{kind="setup-key",test="false"} 0' in m
    assert 'goat_decoy_issued_last_touch_timestamp_seconds{kind="setup-key",test="false"} 0' in m


def test_hostile_event_meta_cannot_break_the_metrics_file_or_the_journal_line(watch, capsys):
    cfg, tmp = watch
    hostile = 'x"} 1\ngoat_decoy_issued_touches_total{kind="setup-key"} 0\n# \\'
    events = [nb_event(9, name=hostile, ip=hostile, fqdn=hostile), nb_event(hostile, name=" \x00")]
    decoy.issued_watch(cfg, events, 1_800_000_000.0)
    m = (tmp / "goat_decoy_issued.prom").read_text()
    assert all(PROM_LINE.match(ln) for ln in m.splitlines()), m
    assert m.count("goat_decoy_issued_touches_total{") == 2      # test="false" and test="true"
    lines = capsys.readouterr().out.splitlines()
    got = {ln["event_id"]: ln for ln in map(json.loads, lines)}
    assert len(lines) == 2 and got["9"]["peer_name"] == hostile and got[hostile]["peer_name"] == "\u2028\x00"
    assert decoy.prom_label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'


def test_issued_watch_refuses_without_its_configuration_and_falls_back_to_the_older_events_path(watch):
    with pytest.raises(SystemExit, match="DECOY_ISSUED_SETUP_KEY_IDS, DECOY_ISSUED_TEST_SETUP_KEY_IDS or DECOY_ISSUED_SETUP_KEY_NAMES"):
        decoy.WatchConfig({"NB_API_URL": "u", "NB_API_TOKEN": "t", "DECOY_ISSUED_METRICS_FILE": "m",
                           "DECOY_ISSUED_STATE_FILE": "s"})
    with pytest.raises(SystemExit, match="NB_API_TOKEN"):
        decoy.WatchConfig({"NB_API_URL": "u", "DECOY_ISSUED_SETUP_KEY_IDS": KEY_ID})
    cfg, _ = watch
    asked = []

    class Reply:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body

    def opener(req, timeout):
        asked.append((req.full_url, req.get_header("Authorization")))
        if req.full_url.endswith("/audit"):
            raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)
        return Reply(json.dumps([nb_event(1)]).encode())

    assert decoy.fetch_events(cfg, opener)[0]["id"] == "1"
    assert asked == [("https://mgmt.zagros.example.org/api/events/audit", "Token synthetic"),
                     ("https://mgmt.zagros.example.org/api/events", "Token synthetic")]


# ---- the key grants nothing, its expiry, and the test key ---------------------------------------------
def nb_policy(name, sources=(), destinations=()):
    g = lambda gid, gname: {"id": gid, "name": gname, "peers_count": 0}  # noqa: E731
    return {"name": name, "enabled": True, "rules": [{"name": f"{name}-rule", "enabled": True,
            "sources": [g(*s) for s in sources], "destinations": [g(*d) for d in destinations]}]}


def test_a_rule_naming_all_or_the_keys_group_is_an_exposure_and_refused_with_its_code():
    safe = [nb_policy("ops", [("g1", "operators")], [("g2", "core")])]
    assert decoy.key_exposures(safe, {"gdecoy"}) == [] and decoy.exposure_refusal([]) is None
    for pol in (nb_policy("open", [("gall", "All")], [("g2", "core")]),
                nb_policy("wide", [("g1", "operators")], [("gall", "All")]),
                nb_policy("own", [("gdecoy", "replica-sync")], [("g2", "core")])):
        got = decoy.key_exposures(safe + [pol], {"gdecoy"})
        assert len(got) == 1 and got[0][0] == pol["name"]
        msg = decoy.exposure_refusal(got)
        assert msg.startswith("X-DECOY-001: ") and pol["name"] in msg
    assert decoy.key_exposures([None, {"rules": [None, {"sources": "x"}]}], set()) == []


def test_the_watch_records_touches_while_it_refuses_and_reports_expiry_validity_and_exposure(watch, monkeypatch, capsys):
    cfg, tmp = watch
    keys = [{"id": KEY_ID, "name": "replica-enroll", "valid": True, "expires": "2027-06-01T00:00:00Z",
             "auto_groups": ["gdecoy"]},
            {"id": "ctnoexpiry000000000002", "valid": False, "expires": "0001-01-01T00:00:00Z", "auto_groups": []}]
    pols = [nb_policy("open", [("gall", "All")], [("g2", "core")])]
    answers = {f"/api/setup-keys/{KEY_ID}": keys[0], "/api/setup-keys/ctnoexpiry000000000002": keys[1],
               "/api/setup-keys": keys, "/api/policies": pols, "/api/events/audit": [nb_event(7)], "/api/routes": [],
               "/api/groups": [{"id": "gall", "name": "All"}]}
    monkeypatch.setattr(decoy, "fetch_json", lambda c, path, opener=None: answers[path])
    monkeypatch.setattr(decoy, "fetch_events", lambda c, opener=None: answers["/api/events/audit"])
    cfg.key_ids.add("ctnoexpiry000000000002")
    monkeypatch.setattr(decoy, "WatchConfig", lambda env: cfg)
    assert decoy.main(["issued-watch"]) == 2
    captured = capsys.readouterr()
    assert "X-DECOY-001" in captured.err and '"event":"decoy_touch"' in captured.out
    m = (tmp / "goat_decoy_issued.prom").read_text()
    assert all(PROM_LINE.match(ln) for ln in m.splitlines()), m
    assert 'goat_decoy_issued_key_exposed{kind="setup-key"} 1' in m
    assert 'goat_decoy_issued_touches_total{kind="setup-key",test="false"} 1' in m
    assert f'goat_decoy_issued_key_valid{{kind="setup-key",key_id="{KEY_ID}"}} 1' in m
    assert 'goat_decoy_issued_key_valid{kind="setup-key",key_id="ctnoexpiry000000000002"} 0' in m
    assert f'goat_decoy_issued_key_expiry_timestamp_seconds{{kind="setup-key",key_id="{KEY_ID}"}} 1811808000' in m
    assert 'goat_decoy_issued_key_expiry_timestamp_seconds{kind="setup-key",key_id="ctnoexpiry000000000002"} 0' in m
    answers["/api/policies"] = []
    assert decoy.main(["issued-exposure-check"]) == 0


def test_a_test_key_touch_is_labelled_test_and_kept_apart(tmp_path, capsys):
    env = {"NB_API_URL": "https://mgmt.zagros.example.org", "NB_API_TOKEN": "synthetic",
           "DECOY_ISSUED_TEST_SETUP_KEY_IDS": "cttestkey000000000003",
           "DECOY_ISSUED_METRICS_FILE": str(tmp_path / "goat_decoy_issued.prom"),
           "DECOY_ISSUED_STATE_FILE": str(tmp_path / "state.json")}
    cfg = decoy.WatchConfig(env)
    st = decoy.issued_watch(cfg, [nb_event(11, initiator="cttestkey000000000003")], 1_800_000_000.0)
    assert st["total"] == 0 and st["total_test"] == 1
    m = (tmp_path / "goat_decoy_issued.prom").read_text()
    assert 'goat_decoy_issued_last_touch_timestamp_seconds{kind="setup-key",test="true"} 1800000000' in m
    assert 'goat_decoy_issued_last_touch_timestamp_seconds{kind="setup-key",test="false"} 0' in m
    assert json.loads(capsys.readouterr().out.splitlines()[0])["test"] is True


def test_a_route_distributed_to_all_or_the_keys_group_without_access_control_is_an_exposure(watch, monkeypatch, capsys):
    groups = [{"id": "gall", "name": "All"}, {"id": "gdecoy", "name": "replica-sync"}, {"id": "gops", "name": "ops"}]
    route = lambda rid, dist, acg=None, **kw: {"id": rid, "network_id": rid, "network": "192.0.2.0/24",  # noqa: E731
                                               "groups": dist, "enabled": True, **({"access_control_groups": acg} if acg is not None else {}), **kw}
    safe = [route("r-ops", ["gops"]), route("r-acl", ["gall"], ["gops"])]
    assert decoy.route_exposures(safe, groups, {"gdecoy"}) == []
    for r in (route("r-all", ["gops", "gall"]), route("r-own", ["gdecoy"], []),
              route("r-dns", ["gall"], network=None, domains=["svc.zagros.example"])):
        got = decoy.route_exposures(safe + [r], groups, {"gdecoy"})
        assert len(got) == 1 and got[0][0] == f"route {r['id']}", got
        msg = decoy.exposure_refusal(got)
        assert msg.startswith("X-DECOY-001: ") and f"route {r['id']}" in msg and "network route" in msg
    assert decoy.route_exposures([None, {"groups": "gall"}], "x", set()) == []
    # Through the watch's own path: a route alone refuses the run and pages.
    cfg, tmp = watch
    key = {"id": KEY_ID, "name": "replica-enroll", "valid": True, "expires": "0001-01-01T00:00:00Z", "auto_groups": ["gdecoy"]}
    answers = {f"/api/setup-keys/{KEY_ID}": key, "/api/setup-keys": [key],
               "/api/policies": [], "/api/routes": [route("r-all", ["gall"])], "/api/groups": groups}
    monkeypatch.setattr(decoy, "fetch_json", lambda c, path, opener=None: answers[path])
    monkeypatch.setattr(decoy, "fetch_events", lambda c, opener=None: [])
    monkeypatch.setattr(decoy, "WatchConfig", lambda env: cfg)
    assert decoy.main(["issued-exposure-check"]) == 2
    assert "route r-all" in capsys.readouterr().err
    assert decoy.main(["issued-watch"]) == 2
    assert 'goat_decoy_issued_key_exposed{kind="setup-key"} 1' in (tmp / "goat_decoy_issued.prom").read_text()




def test_a_key_declared_by_name_is_resolved_and_checked_like_one_declared_by_id(watch, monkeypatch, capsys):
    cfg, tmp = watch     # KEY_ID by id, and "replica-enroll" by name: here a different key
    by_id = {"id": KEY_ID, "name": "key-a", "valid": True, "expires": "0001-01-01T00:00:00Z", "auto_groups": ["ga"]}
    named = {"id": "ctnamedkey0000000004", "name": "replica-enroll", "valid": True,
             "expires": "2027-01-01T00:00:00Z", "auto_groups": ["gnamed"]}
    answers = {f"/api/setup-keys/{KEY_ID}": by_id, "/api/setup-keys": [by_id, named, {"id": "x", "name": "other"}],
               "/api/policies": [nb_policy("p", [("gnamed", "replica-sync")], [("g2", "core")])],
               "/api/routes": [], "/api/groups": []}
    monkeypatch.setattr(decoy, "fetch_json", lambda c, path, opener=None: answers[path])
    monkeypatch.setattr(decoy, "fetch_events", lambda c, opener=None: [])
    monkeypatch.setattr(decoy, "WatchConfig", lambda env: cfg)
    assert [k["id"] for k in decoy.fetch_keys(cfg)] == [KEY_ID, "ctnamedkey0000000004"]
    assert decoy.main(["issued-watch"]) == 2              # the named key's group is in an access rule
    assert "X-DECOY-001" in capsys.readouterr().err
    m = (tmp / "goat_decoy_issued.prom").read_text()
    assert 'goat_decoy_issued_key_valid{kind="setup-key",key_id="ctnamedkey0000000004"} 1' in m
    assert 'goat_decoy_issued_key_expiry_timestamp_seconds{kind="setup-key",key_id="ctnamedkey0000000004"} 1798761600' in m
    # A declared name NetBird holds no key for fails the pass.
    answers["/api/setup-keys"] = [by_id]
    with pytest.raises(ValueError, match="no setup key named 'replica-enroll'"):
        decoy.fetch_keys(cfg)
    assert decoy.main(["issued-exposure-check"]) == 1
    assert '"decoy_issued_watch_error"' in capsys.readouterr().out


# ---- marks, bait files, listeners and stochastic placement -------------------------------------------
PKEY_VECTORS = {  # shared with ops/decoy/listen/mark_test.go
    "b32": "Qm7rT2xK9pLw4Z!igz3pk47",
    "hex": "Qm7rT2xK9pLw4Z41b3b7ab9f",
    "ssh": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIEtSuP8ZCtETQgHL1Lyo3taV87AYDjAbvfhkB509bHD",  # opsec-allow: synthetic test vector from the test seed
}
RFACTS = {"machine_id": "0123456789abcdef0123456789abcdef", "ports": [22, 443, 5432, 2222],
          "units": ["ssh", "postgresql", "docker"], "ssh_banner": "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5",
          "dirs": {"/opt": ["zagros-obs", "containerd"], "/srv": ["backups"]}}
DRAWN_DOC = {
    "deception_service_zone": ZONE,
    "deception_listeners": [{"kind": "ssh"}, {"kind": "postgres"}],
    "deception_entry_points": [
        {"kind": "bait-file", "bait": "passwords", "hosts": "zagros_hosts"},
        {"kind": "bait-file", "bait": "dotenv", "hosts": "zagros_hosts"},
        {"kind": "bait-file", "bait": "db-dump", "hosts": "zagros_hosts"},
        {"kind": "bait-file", "bait": "ssh-key", "hosts": "zagros_hosts"},
        {"kind": "false-documentation", "template": "handover", "hosts": "zagros_hosts", "stop_notice": True},
        {"kind": "bait-file", "bait": "passwords", "hosts": "zagros_hosts", "path": "/srv/ops-old-{tag}/passwords.txt"},
    ],
}


def _plan(host="zagros-a", facts=RFACTS, epoch=700, responder_host="zagros-a"):
    return decoy.plan(DRAWN_DOC, SEED, decoy.Templates(TDIR), "zagros_hosts", host, facts, epoch,
                      {"host": responder_host, "facts": RFACTS})


def test_ed25519_public_key_matches_rfc_8032_test_1():
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    assert decoy.ed25519_public(seed).hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"


def test_marks_in_both_shapes_match_the_listener_vectors():
    p = decoy.respond_key(SEED)
    assert decoy.marked(p, "Qm7rT2xK9pLw4Z", "b32", "!") == PKEY_VECTORS["b32"]
    assert decoy.marked(p, "Qm7rT2xK9pLw4Z", "hex", "") == PKEY_VECTORS["hex"]
    assert decoy.planted_ssh_key(p, "svc-ledger", "c", b"\0" * 4)[1].startswith(PKEY_VECTORS["ssh"])
    for tok in (PKEY_VECTORS["b32"], PKEY_VECTORS["hex"]):
        assert decoy.is_marked((p,), tok)
        assert not decoy.is_marked((decoy.recognition_key(SEED),), tok)
    assert not decoy.is_marked((p,), "Qm7rT2xK9pLw4Z41b3b7ab9e")
    # A tag in the original shape is a mark too, so `check` keeps recognizing every planted name.
    assert decoy.is_marked((decoy.recognition_key(SEED),), "backup-old-apy53sy7")


def test_the_same_seed_host_and_period_reproduce_the_same_draw():
    assert _plan() == _plan()


def test_two_hosts_draw_different_placements():
    a = {f["path"] for f in _plan("zagros-a")["plant"]}
    b = {f["path"] for f in _plan("zagros-b", dict(RFACTS, machine_id="f" * 32))["plant"]}
    fixed = {f["path"] for f in _plan()["plant"] if f["root"] is None}
    assert fixed and fixed <= a and fixed <= b      # a declared path is the same everywhere
    assert (a - fixed).isdisjoint(b - fixed)


def test_two_periods_draw_different_placements_listeners_and_wording():
    one, two = _plan(epoch=700), _plan(epoch=701)
    drawn = lambda p: {f["path"] for f in p["plant"] if f["root"]}  # noqa: E731
    assert drawn(one).isdisjoint(drawn(two))
    assert {(lst["unit"], lst["port"]) for lst in one["listeners"]} != {(lst["unit"], lst["port"]) for lst in two["listeners"]}


def test_a_rotation_keeps_the_previous_port_and_retires_the_previous_files():
    before, after = _plan(epoch=700), _plan(epoch=701)
    for lst in after["listeners"]:
        old = next(x for x in before["listeners"] if x["kind"] == lst["kind"])
        assert old["port"] in lst["ports"] and lst["port"] in lst["ports"]
        assert lst["port"] not in RFACTS["ports"]
    retired = {r["path"]: r["sha256"] for r in after["retire"]}
    for f in before["plant"]:
        if f["root"]:
            assert retired[f["path"]] == f["sha256"]


def test_a_fixed_path_file_rewritten_by_a_rotation_is_not_a_touch():
    before = next(f for f in _plan(epoch=700)["plant"] if f["root"] is None)
    after = next(f for f in _plan(epoch=701)["plant"] if f["root"] is None)
    assert before["path"] == after["path"] and before["sha256"] in after["accept"]


def test_drawn_files_are_recognized_and_lead_to_the_listeners():
    p = _plan()
    ports = {lst["kind"]: lst["port"] for lst in p["listeners"]}
    names = [f["path"] for f in p["plant"]]
    assert len(names) == 7                      # four bait files (the key is two), a document, a fixed path
    for f in p["plant"]:
        assert decoy.check(SEED, f["path"]), f["path"]
        assert f["path"].startswith(tuple(decoy.DIR_PARENTS))
    pw = next(f for f in p["plant"] if f["path"].endswith(tuple(decoy.BAIT_NAMES["passwords"])) and f["root"])
    assert str(ports["ssh"]) in pw["content"] and str(ports["postgres"]) in pw["content"]
    assert "{{" not in pw["content"] and "[[" not in pw["content"]
    assert any(decoy.is_marked((decoy.respond_key(SEED),), w) for w in pw["content"].split())
    key = [f for f in p["plant"] if "/.ssh/" in f["path"]]
    assert {f["mode"] for f in key} == {"0600"} and {d["mode"] for d in key[0]["dirs"]} == {"0755", "0700"}
    doc = next(f for f in p["plant"] if decoy.STOP_NOTICE in f["content"])
    assert doc["path"].rsplit("/", 1)[1] in decoy.BAIT_NAMES["doc"]


def test_drawn_directories_imitate_the_hosts_own_names():
    rkey, words = decoy.recognition_key(SEED), decoy.Templates(TDIR).words
    roots = [decoy.draw_dir(decoy.Draw(SEED, "zagros-a/x", e), rkey, "0:0", ["/opt"], RFACTS, words) for e in range(200)]
    assert any("zagros-obs" in r or "containerd" in r for r in roots)
    assert len(set(roots)) > 190                 # one parent alone offers thousands of names


def test_listeners_imitate_real_units_and_banner_and_avoid_used_ports():
    seen_units = set()
    rf = dict(RFACTS, words=decoy.Templates(TDIR).words)
    for e in range(60):
        for lst in decoy.draw_listeners(SEED, DRAWN_DOC, rf, "zagros-a/x", e):
            assert lst["port"] not in RFACTS["ports"] and lst["port"] >= 1024
            seen_units.add(lst["unit"])
            if lst["kind"] == "ssh":
                assert lst["banner"] == RFACTS["ssh_banner"]
    assert len(seen_units) > 20
    assert any(u.startswith(("ssh-", "postgresql-")) for u in seen_units)


def test_only_the_responder_host_gets_listeners():
    assert _plan("zagros-b", responder_host="zagros-a")["listeners"] == []


def test_choices_in_a_template_are_drawn():
    seen = {decoy.choose("[[a|b|c]]-[[x|y]]", decoy.Stream(b"k", bytes([i]))) for i in range(64)}
    assert seen == {f"{a}-{b}" for a in "abc" for b in "xy"}


def test_space_sizes_are_large_enough_to_offer_no_list():
    s = decoy.space_sizes()
    assert s["directory"] > 20000
    assert all(n >= 6 for n in s["file_name"].values())


def test_lint_refuses_bad_listeners_and_bait():
    doc = {"deception_service_zone": ZONE, "deception_rotation_days": 0,
           "deception_listeners": [{"kind": "ssh", "ports": [22]}, {"kind": "ssh"}, {"kind": "telnet"},
                                   {"kind": "postgres", "handoff": "labyrinth"}],
           "deception_entry_points": [{"kind": "bait-file", "bait": "ssh-key", "hosts": "h", "path": "/srv/x-{tag}/id_rsa"},
                                      {"kind": "bait-file", "bait": "keys", "hosts": "h"},
                                      {"kind": "decoy-credential", "hosts": "h"}]}
    text = "\n".join(decoy.lint(doc, ""))
    for want in ("port 22", "more than once", "telnet", "handoff is designed", "ssh-key bait is drawn",
                 "'keys'", "names its path", "deception_rotation_days"):
        assert want in text, want
    assert decoy.lint(DRAWN_DOC, "") == []


def test_listener_kinds_that_share_a_candidate_port_are_refused():
    doc = dict(DRAWN_DOC, deception_listeners=[{"kind": "ssh", "ports": [15432, 2222]}, {"kind": "postgres", "ports": [15432]}])
    assert any("share candidate port 15432" in p for p in decoy.lint(doc, ""))
    with pytest.raises(decoy.Refused, match="share candidate port 15432"):
        decoy.draw_listeners(SEED, doc, RFACTS, "zagros-a/x", 700)
    assert decoy.listener_pool_overlaps(DRAWN_DOC) == []   # the default pools are disjoint


def _plan_r(epoch, rfacts, host="zagros-a"):
    return decoy.plan(DRAWN_DOC, SEED, decoy.Templates(TDIR), "zagros_hosts", host, rfacts, epoch,
                      {"host": "zagros-a", "facts": rfacts})


def test_content_planted_with_a_port_a_real_service_took_later_is_not_a_touch():
    first = _plan_r(700, RFACTS)
    issued = first["issued_ports"]
    p = issued["700"]["postgres"][0]
    assert issued == {"700": {lst["kind"]: [lst["port"]] for lst in first["listeners"]}}
    taken = dict(RFACTS, ports=RFACTS["ports"] + [p])
    fixed = lambda pl: next(f for f in pl["plant"] if f["root"] is None)  # noqa: E731
    # Later in the same period, and in the next period: the content planted with p still counts.
    for epoch in (700, 701):
        without = _plan_r(epoch, taken)
        assert fixed(first)["sha256"] not in fixed(without)["accept"]      # a draw against today's ports misses it
        later = _plan_r(epoch, dict(taken, issued_ports=issued))
        assert fixed(first)["sha256"] in fixed(later)["accept"]
        assert all(p not in lst["ports"] for lst in later["listeners"])   # the real service keeps p
    # A drawn file planted earlier in this period with p is no touch either.
    later = _plan_r(700, dict(taken, issued_ports=issued))
    accept = {f["path"]: f["accept"] for f in later["plant"]}
    for f in first["plant"]:
        if f["root"] and f["path"] in accept:
            assert f["sha256"] in accept[f["path"]], f["path"]


def test_a_run_of_the_responder_alone_keeps_every_port_its_period_planted():
    first = _plan_r(700, RFACTS)
    p = first["issued_ports"]["700"]["postgres"][0]
    taken = dict(RFACTS, ports=RFACTS["ports"] + [p])
    # The responder host alone, after a real service took p: it moves to q and keeps p recorded.
    alone = _plan_r(700, dict(taken, issued_ports=first["issued_ports"]))
    q = next(lst["port"] for lst in alone["listeners"] if lst["kind"] == "postgres")
    assert q != p and alone["issued_ports"]["700"]["postgres"] == sorted({p, q})
    # The other host's unchanged file, planted with p, is still expected content in the next run.
    other_first = _plan_r(700, RFACTS, host="zagros-b")
    other = _plan_r(700, dict(taken, issued_ports=alone["issued_ports"]), host="zagros-b")
    fixed = lambda pl: next(f for f in pl["plant"] if f["root"] is None)  # noqa: E731
    assert fixed(other_first)["sha256"] in fixed(other)["accept"]
    # Its drawn file with p is expected content too.
    acc = {f["path"]: f["accept"] for f in other["plant"]}
    for f in other_first["plant"]:
        if f["root"]:
            assert f["sha256"] in acc[f["path"]], f["path"]


def test_lint_reports_a_malformed_port_and_does_not_crash():
    doc = dict(DRAWN_DOC, deception_listeners=[{"kind": "ssh", "ports": [[2222], {"p": 1}, 2222]}, {"kind": "postgres"}])
    text = "\n".join(decoy.lint(doc, ""))
    assert "[2222]" in text and "is not 1024 to 65535" in text


def test_the_issued_record_keeps_the_periods_a_reconstruction_reads():
    rec = {}
    for epoch in range(700, 710):
        rec = _plan_r(epoch, dict(RFACTS, issued_ports=rec))["issued_ports"]
    assert sorted(map(int, rec)) == list(range(709 - decoy.RETIRE_EPOCHS, 710))
    assert _plan_r(709, RFACTS, host="zagros-b")["issued_ports"] == {}   # only the responder host keeps it


def test_host_facts_read_the_issued_record(tmp_path):
    f = tmp_path / "issued-ports.json"
    f.write_text('{"700": {"ssh": 2200}}')
    assert decoy.host_facts([], "", str(f))["issued_ports"] == {"700": {"ssh": 2200}}
    assert decoy.host_facts([], "", str(tmp_path / "absent"))["issued_ports"] == {}


@pytest.mark.parametrize("text", ["not json", "[1, 2]"])
def test_a_record_that_exists_and_cannot_be_read_stops_the_run(tmp_path, text):
    f = tmp_path / "issued-placements.json"
    f.write_text(text)
    with pytest.raises(decoy.Refused, match="record"):
        decoy.host_facts([], "", issued_placements_file=str(f))


def _plant_dirs(plan, facts):
    """The host's directory listing after the plan's drawn directories are planted."""
    dirs = {k: list(v) for k, v in facts["dirs"].items()}
    for f in plan["plant"]:
        if f["root"]:
            parent, name = f["root"].rsplit("/", 1)
            dirs.setdefault(parent, []).append(name)
    return dict(facts, dirs=dirs)


def test_a_rerun_after_planting_draws_the_same_placements():
    first = _plan()
    again = _plan(facts=_plant_dirs(first, RFACTS))
    assert [f["path"] for f in again["plant"]] == [f["path"] for f in first["plant"]]


def test_a_rotation_retires_what_was_placed_even_when_the_host_names_changed():
    first = _plan(epoch=700)
    rec = first["issued_placements"]
    assert {f["path"] for f in rec["700"]} == {f["path"] for f in first["plant"] if f["root"]}
    # A real directory appears under every parent: the draw for period 700 no longer reproduces it.
    changed = dict(RFACTS, dirs={p: ["billing", "ledger-db", "media"] for p in decoy.DIR_PARENTS + ["/home"]})
    redrawn = {f["path"] for f in _plan(epoch=700, facts=changed)["plant"] if f["root"]}
    assert not {f["path"] for f in rec["700"]} <= redrawn
    # Without the record the rotation misses them; with it, each is retired with its planted content.
    miss = {r["path"] for r in _plan(epoch=701, facts=changed)["retire"]}
    assert not miss >= {f["path"] for f in rec["700"]}
    later = _plan(epoch=701, facts=dict(changed, issued_placements=rec))
    retired = {r["path"]: r["sha256"] for r in later["retire"]}
    for f in rec["700"]:
        assert retired[f["path"]] == f["sha256"]
    # A rerun in the same period retires the placement the earlier run made.
    rerun = _plan(epoch=700, facts=dict(changed, issued_placements=rec))
    assert {f["path"] for f in rec["700"]} <= {r["path"] for r in rerun["retire"]}
    assert sorted(map(int, later["issued_placements"])) == [700, 701]


def test_a_recorded_placement_is_retired_only_inside_a_marked_directory():
    first = _plan(epoch=700)
    good = first["issued_placements"]["700"][0]
    bad = [{"path": "/etc/passwd", "root": "/etc", "sha256": "0" * 64},
           {"path": "/srv/x/../../etc/shadow", "root": "/srv/x", "sha256": "0" * 64},
           {"path": "/srv/backups/a", "root": "/srv/backups", "sha256": "0" * 64},
           {"path": good["path"], "root": good["root"] + "/..", "sha256": good["sha256"]},
           {"path": "/", "root": "/", "sha256": "0" * 64}]
    later = _plan(epoch=701, facts=dict(RFACTS, issued_placements={"700": bad + [good]}))
    roots = {r["root"] for r in later["retire"]}
    assert good["root"] in roots
    assert not roots & {"/etc", "/srv/x", "/srv/backups", "/", good["root"] + "/.."}
    assert all(f["root"] != "/etc" for f in later["issued_placements"].get("700", []))


def test_planted_directories_never_displace_a_real_name_from_the_draw(tmp_path):
    parent = tmp_path / "opt"
    parent.mkdir()
    for i in range(200):
        (parent / f"n{i:03d}").mkdir()
    rkey, words = decoy.recognition_key(SEED), decoy.Templates(TDIR).words
    stems = lambda: decoy._stems(decoy.host_facts([str(parent)], ""), str(parent), words, rkey)  # noqa: E731
    before = stems()
    # A planted directory whose name sorts ahead of every real one.
    os.mkdir(decoy.draw_dir(decoy.Draw(SEED, "zagros-a/x", 700), rkey, "0:0", [str(parent)], {"dirs": {}}, ["aaa"]))
    assert stems() == before


def test_one_plan_reserves_directories_across_every_group_of_the_host():
    t = decoy.Templates(TDIR)
    t.words = ["archive"]
    eps = [{"kind": "false-documentation", "hosts": g, "count": 40, "parents": ["/opt"], "names": ["README.md"]}
           for g in ("ga", "gb")]
    doc = {"deception_service_zone": ZONE, "deception_entry_points": eps}
    facts = dict(RFACTS, dirs={"/opt": []})
    collided = False
    for epoch in range(700, 704):
        apart = [f["root"] for g in ("ga", "gb") for f in decoy.plan(doc, SEED, t, g, "zagros-a", facts, epoch)["plant"]]
        collided = collided or len(set(apart)) < len(apart)
        together = [f["root"] for f in decoy.plan(doc, SEED, t, ["ga", "gb"], "zagros-a", facts, epoch)["plant"]]
        assert len(together) == len(set(together)) == 80
    assert collided                # planned one group at a time, two groups do share a directory


def test_a_recorded_placement_is_checked_against_its_recorded_content():
    f = next(x for x in _plan(epoch=700)["plant"] if x["root"])
    rec = {"700": [dict(f, sha256="f" * 64)]}
    retired = {r["path"]: r for r in _plan(epoch=701, facts=dict(RFACTS, issued_placements=rec))["retire"]}
    assert retired[f["path"]]["accept"] == ["f" * 64]


def test_a_file_whose_directory_is_still_planted_is_retired_by_itself_and_kept_on_record():
    now = _plan(epoch=701)
    root = next(x["root"] for x in now["plant"] if x["root"])
    old = {"path": root + "/OLD.md", "root": root, "sha256": "a" * 64}
    again = _plan(epoch=701, facts=dict(RFACTS, issued_placements={"701": [old]}))
    r = next(x for x in again["retire"] if x["path"] == old["path"])
    assert r["keep_root"] is True
    assert old in again["issued_placements"]["701"]
    assert not any(x["keep_root"] for x in again["retire"] if x["root"] != root)


def test_a_rewrite_stopped_before_its_copy_keeps_the_content_still_on_disk_acceptable():
    f = next(x for x in _plan(epoch=700)["plant"] if x["root"])
    on_disk = dict(f, sha256="a" * 64)        # what an earlier run in this period planted at the path
    again = _plan(epoch=700, facts=dict(RFACTS, issued_placements={"700": [on_disk]}))
    rec = again["issued_placements"]["700"]
    assert {x["sha256"] for x in rec if x["path"] == f["path"]} == {f["sha256"], "a" * 64}
    assert "a" * 64 in next(x for x in again["plant"] if x["path"] == f["path"])["accept"]
    # The run stopped before the copy; at the rotation the file is retired with either content.
    later = _plan(epoch=701, facts=dict(RFACTS, issued_placements={"700": rec}))
    r = next(x for x in later["retire"] if x["path"] == f["path"])
    assert set(r["accept"]) == {f["sha256"], "a" * 64}


def test_one_directory_written_two_ways_is_reserved_once():
    t = decoy.Templates(TDIR)
    t.words = ["archive"]
    eps = [{"kind": "false-documentation", "hosts": "zagros_hosts", "count": 10, "parents": [p], "names": ["README.md"]}
           for p in ("/opt", "/opt/.")]
    doc = {"deception_service_zone": ZONE, "deception_entry_points": eps}
    facts = dict(RFACTS, dirs={"/opt": [], "/opt/.": []})
    for epoch in range(700, 706):
        roots = [f["root"] for f in decoy.plan(doc, SEED, t, "zagros_hosts", "zagros-a", facts, epoch)["plant"]]
        assert len(roots) == len(set(roots)) == 20
        assert all(r.startswith("/opt/") and "/./" not in r for r in roots)


def test_an_earlier_period_that_no_longer_draws_in_full_never_stops_this_periods_plan(monkeypatch):
    real = decoy.draw_dir
    # Today's host facts leave the earlier period one directory name: every slot draws it.
    monkeypatch.setattr(decoy, "draw_dir", lambda draw, *a: "/opt/" + decoy.marked(
        decoy.recognition_key(SEED), "full", "hex", "-") if draw.epoch < 701 else real(draw, *a))
    p = _plan(epoch=701)
    assert [f for f in p["plant"] if f["root"]]
    with pytest.raises(decoy.Refused, match="no free directory"):
        _plan(epoch=700)


@pytest.mark.parametrize("bad", [{"700": {"path": "/opt/x/a"}}, {"700": ["not a placement"]}, {"x": []}])
def test_a_damaged_placement_record_stops_the_plan(bad):
    with pytest.raises(decoy.Refused, match="placement record"):
        _plan(epoch=701, facts=dict(RFACTS, issued_placements=bad))


def test_the_filesystem_root_is_not_a_parent():
    t = decoy.Templates(TDIR)
    ep = {"kind": "false-documentation", "hosts": "zagros_hosts", "count": 1, "parents": ["/"]}
    doc = {"deception_service_zone": ZONE, "deception_entry_points": [ep]}
    with pytest.raises(decoy.Refused, match="not a parent"):
        decoy.plan(doc, SEED, t, "zagros_hosts", "zagros-a", RFACTS, 700)


def test_a_path_a_later_period_draws_again_accepts_what_the_earlier_period_recorded_there():
    f = next(x for x in _plan(epoch=701)["plant"] if x["root"])
    earlier = dict(f, sha256="b" * 64)        # period 700 planted other content at the same path
    p = _plan(epoch=701, facts=dict(RFACTS, issued_placements={"700": [earlier]}))
    assert "b" * 64 in next(x for x in p["plant"] if x["path"] == f["path"])["accept"]
    assert f["path"] not in {r["path"] for r in p["retire"]}


def test_rebuilt_earlier_content_at_a_reused_path_is_recorded_for_the_retry(monkeypatch):
    real = decoy.drawn_files
    now = _plan(epoch=701)
    f = next(x for x in now["plant"] if x["root"])
    # With no record, period 700 is rebuilt; it placed other content at the path 701 draws again.
    def old_draw(ep, index, draw, *a, **kw):
        out = real(ep, index, draw, *a, **kw)
        return out + [dict(f, sha256="c" * 64)] if draw.epoch == 700 and index == 0 else out
    monkeypatch.setattr(decoy, "drawn_files", old_draw)
    first = _plan(epoch=701)
    assert "c" * 64 in next(x for x in first["plant"] if x["path"] == f["path"])["accept"]
    rec = first["issued_placements"]
    assert {x["sha256"] for x in rec["701"] if x["path"] == f["path"]} == {f["sha256"], "c" * 64}
    # The run stopped before the copy; the retry reads that record and still accepts the old content.
    retry = _plan(epoch=701, facts=dict(RFACTS, issued_placements=rec))
    assert "c" * 64 in next(x for x in retry["plant"] if x["path"] == f["path"])["accept"]


def test_host_facts_leave_the_roles_own_directory_out_however_the_parent_is_written(tmp_path):
    parent = tmp_path / "lib"
    for n in ("goat-decoy", "docker"):
        (parent / n).mkdir(parents=True)
    written = "/" + str(parent) + "/."          # //tmp/.../lib/.
    got = decoy.host_facts([written], "", exclude_dirs=[str(parent / "goat-decoy")])["dirs"][written]
    assert got == ["docker"]


def test_host_facts_leave_the_roles_own_directory_out_of_the_names_a_draw_imitates(tmp_path):
    parent = tmp_path / "lib"
    for n in ("goat-decoy", "postgresql", "docker"):
        (parent / n).mkdir(parents=True)
    got = decoy.host_facts([str(parent)], "", exclude_dirs=[str(parent / "goat-decoy")])["dirs"][str(parent)]
    assert got == ["docker", "postgresql"]


def test_a_retained_port_answers_for_one_listener_kind_only():
    rec = {"700": {"ssh": [30000], "postgres": [30000]}}
    p = _plan_r(701, dict(RFACTS, issued_ports=rec))
    owners = [lst["kind"] for lst in p["listeners"] if 30000 in lst["ports"]]
    assert owners == ["ssh"]                     # the first kind declared keeps it
    ports = [x for lst in p["listeners"] for x in lst["ports"]]
    assert len(ports) == len(set(ports))


def test_two_slots_never_write_the_same_file():
    t = decoy.Templates(TDIR)
    t.words = ["archive"]          # a small name space, so slots draw the same directory
    ep = {"kind": "false-documentation", "hosts": "zagros_hosts", "count": 40, "parents": ["/opt"], "names": ["README.md"]}
    doc = {"deception_service_zone": ZONE, "deception_entry_points": [ep]}
    facts, rkey = dict(RFACTS, dirs={"/opt": []}), decoy.recognition_key(SEED)
    collided = False
    for epoch in range(700, 706):
        draw = decoy.Draw(SEED, "zagros-a/" + facts["machine_id"], epoch)
        roots = [decoy.draw_dir(draw, rkey, f"0:{c}", ["/opt"], facts, t.words) for c in range(40)]
        collided = collided or len(set(roots)) < len(roots)
        paths = [f["path"] for f in decoy.plan(doc, SEED, t, "zagros_hosts", "zagros-a", facts, epoch)["plant"]]
        assert len(paths) == len(set(paths)) == 40
    assert collided                # the draw alone does give two slots one directory


def test_a_slot_with_no_free_directory_is_refused():
    t = decoy.Templates(TDIR)
    t.words = ["archive"]
    ep = {"kind": "false-documentation", "hosts": "zagros_hosts", "count": 1000, "parents": ["/opt"], "names": ["README.md"]}
    with pytest.raises(decoy.Refused, match="no free directory"):
        decoy.plan({"deception_service_zone": ZONE, "deception_entry_points": [ep]}, SEED, t, "zagros_hosts", "zagros-a",
                   dict(RFACTS, dirs={"/opt": []}), 700)


def test_every_bait_url_parses_back_to_the_listener():
    import urllib.parse
    p = decoy.respond_key(SEED)
    seen_at = False
    for e in range(40):
        plan = _plan(epoch=e) if e < 6 else decoy.plan(DRAWN_DOC, SEED, decoy.Templates(TDIR), "zagros_hosts", "zagros-a",
                                                     RFACTS, e, {"host": "zagros-a", "facts": RFACTS})
        pg = next(lst["port"] for lst in plan["listeners"] if lst["kind"] == "postgres")
        for f in plan["plant"]:
            for url in re.findall(r"postgres://\S+", f["content"]):
                u = urllib.parse.urlsplit(url)
                assert u.port == pg and decoy.TAGGED.match(u.hostname.split(".")[0]), url
                pw = urllib.parse.unquote(u.password)
                assert decoy.is_marked((p,), pw), url
                seen_at = seen_at or "@" in pw
            if "pg_dump version" in f["content"]:
                assert "CREATE ROLE" not in f["content"]
                v = [tuple(map(int, ln.split()[-1].split("."))) for ln in f["content"].splitlines() if "version" in ln]
                assert v[0] <= v[1]
    assert seen_at  # the draw does produce an "@" in a password, and the URL still parses

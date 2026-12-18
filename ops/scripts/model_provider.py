#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""model_provider.py — the one model-API client for goat's translation tools.

translate-ftl.py and translate-po.py send their requests through complete().
Three providers are accepted, each over plain HTTPS with the standard library:

  azure-openai  Azure OpenAI chat completions (the default). Key in the
                `api-key` header; the model is the Azure deployment name.
  vertex        Google Vertex AI, Gemini models only (publisher `google`).
                Bearer access token, e.g. from `gcloud auth print-access-token`.
  bedrock       AWS Bedrock Converse API with a Bedrock API key (bearer),
                non-Anthropic models named by their own model id.

The project does not use Anthropic model APIs in goat. resolve() refuses, before
any request: a model or deployment name containing `anthropic` or `claude`; a
Bedrock ARN or inference-profile id (they do not name the model that runs); an
Azure endpoint other than an Azure OpenAI resource (`*.openai.azure.com`,
`*.cognitiveservices.azure.com`), which keeps out the Azure AI Foundry endpoints
that serve other vendors' models. complete() follows no redirect, so the key goes
only to the endpoint resolve() checked. It refuses a reply whose reported model names
either word, and an Azure OpenAI or Vertex reply that reports no model: a deployment
name does not show the model behind it. (A Bedrock Converse reply never reports one;
the request names the model itself.) A reply that did not end normally, such as one
cut off at the output limit, is an error, never a translation.

No provider has a default model, because a model named here would one day be retired.

Configuration, all from the environment:

  GOAT_TRANSLATE_PROVIDER                 azure-openai | vertex | bedrock
  GOAT_TRANSLATE_AZURE_OPENAI_KEY         secret
  GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT    https://<resource>.openai.azure.com
  GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT  the deployment name (--model overrides)
  GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN      secret
  GOAT_TRANSLATE_VERTEX_PROJECT           Google Cloud project id
  GOAT_TRANSLATE_VERTEX_LOCATION          default `global`
  GOAT_TRANSLATE_VERTEX_MODEL             a gemini-... model id (--model overrides)
  GOAT_TRANSLATE_BEDROCK_API_KEY          secret
  GOAT_TRANSLATE_BEDROCK_REGION           a region that serves the model in-region,
                                          e.g. us-east-1
  GOAT_TRANSLATE_BEDROCK_MODEL            the model's own id (--model overrides)
  GOAT_TRANSLATE_MAX_OUTPUT               output limit per request; default 16384 for
                                          azure-openai and vertex, 5000 for bedrock.
                                          Set it when the model allows less or more.

  model_provider.py --self-test   refusals and each provider's request and
                                  reply handling, against a stub and two local
                                  servers; no outside network
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

PROVIDERS = ("azure-openai", "vertex", "bedrock")
DEFAULT_PROVIDER = "azure-openai"
MODEL_ENV = {
    "azure-openai": "GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT",
    "vertex": "GOAT_TRANSLATE_VERTEX_MODEL",
    "bedrock": "GOAT_TRANSLATE_BEDROCK_MODEL",
}
MAX_OUTPUT_ENV = "GOAT_TRANSLATE_MAX_OUTPUT"
MAX_OUTPUT = {"azure-openai": 16384, "vertex": 16384, "bedrock": 5000}
# The end reasons of a complete reply, and the one that means the limit cut it off.
NORMAL_END = {"azure-openai": ("stop",), "vertex": ("STOP",), "bedrock": ("end_turn", "stop_sequence")}
CUT_OFF = {"azure-openai": "length", "vertex": "MAX_TOKENS", "bedrock": "max_tokens"}
REQUIRED_ENV = {
    "azure-openai": ("GOAT_TRANSLATE_AZURE_OPENAI_KEY", "GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT"),
    "vertex": ("GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN", "GOAT_TRANSLATE_VERTEX_PROJECT"),
    "bedrock": ("GOAT_TRANSLATE_BEDROCK_API_KEY", "GOAT_TRANSLATE_BEDROCK_REGION"),
}
REASON = "the project does not use Anthropic model APIs in goat"
REFUSED_NAME = re.compile(r"anthropic|claude", re.IGNORECASE)
AZURE_HOSTS = (".openai.azure.com", ".cognitiveservices.azure.com")
# Bedrock's system inference profiles put a geography in front of the model id
# (us.amazon.nova-pro-v1:0); application profiles are ARNs. Neither is accepted.
BEDROCK_GEO = {"us", "us-gov", "eu", "apac", "global", "jp", "au", "ca"}
GEMINI = re.compile(r"^gemini-[a-z0-9.-]+$")
LOCATION = re.compile(r"^[a-z0-9-]+$")
API_VERSION_AZURE = "2024-10-21"
RETRY_CODES = (429, 500, 502, 503, 504)


class Refused(Exception):
    """A configuration the project does not allow. Never retried; stops the run."""


@dataclass
class Target:
    provider: str
    model: str
    url: str
    headers: dict = field(default_factory=dict)
    max_tokens: int = 0


def _refuse_name(what: str, value: str) -> None:
    if REFUSED_NAME.search(value):
        raise Refused(f"{what} {value!r} refused: {REASON}")


def environment() -> dict:
    """Every setting, read by its literal name: generate-envrc-example.py finds a
    variable only where the code names it."""
    return {
        "GOAT_TRANSLATE_PROVIDER": os.environ.get("GOAT_TRANSLATE_PROVIDER"),
        "GOAT_TRANSLATE_AZURE_OPENAI_KEY": os.environ.get("GOAT_TRANSLATE_AZURE_OPENAI_KEY"),
        "GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT": os.environ.get("GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT"),
        "GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT": os.environ.get("GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT"),
        "GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN": os.environ.get("GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN"),
        "GOAT_TRANSLATE_VERTEX_PROJECT": os.environ.get("GOAT_TRANSLATE_VERTEX_PROJECT"),
        "GOAT_TRANSLATE_VERTEX_LOCATION": os.environ.get("GOAT_TRANSLATE_VERTEX_LOCATION"),
        "GOAT_TRANSLATE_VERTEX_MODEL": os.environ.get("GOAT_TRANSLATE_VERTEX_MODEL"),
        "GOAT_TRANSLATE_BEDROCK_API_KEY": os.environ.get("GOAT_TRANSLATE_BEDROCK_API_KEY"),
        "GOAT_TRANSLATE_BEDROCK_REGION": os.environ.get("GOAT_TRANSLATE_BEDROCK_REGION"),
        "GOAT_TRANSLATE_BEDROCK_MODEL": os.environ.get("GOAT_TRANSLATE_BEDROCK_MODEL"),
        "GOAT_TRANSLATE_MAX_OUTPUT": os.environ.get("GOAT_TRANSLATE_MAX_OUTPUT"),
    }


def provider_from_env(flag: "str | None", env: "dict | None" = None) -> str:
    env = environment() if env is None else env
    p = flag or env.get("GOAT_TRANSLATE_PROVIDER") or DEFAULT_PROVIDER
    if p not in PROVIDERS:
        raise Refused(f"provider {p!r} refused: accepted are {', '.join(PROVIDERS)} ({REASON})")
    return p


def missing_env(provider: str, model: "str | None", env: "dict | None" = None) -> list[str]:
    env = environment() if env is None else env
    missing = [v for v in REQUIRED_ENV[provider] if not env.get(v)]
    if not model and not env.get(MODEL_ENV[provider]):
        missing.append(f"{MODEL_ENV[provider]} (or --model)")
    return missing


def _max_output(provider: str, env: dict) -> int:
    value = env.get(MAX_OUTPUT_ENV)
    if not value:
        return MAX_OUTPUT[provider]
    if not re.fullmatch(r"[1-9][0-9]{0,6}", value):
        raise Refused(f"{MAX_OUTPUT_ENV} {value!r} refused: a whole number of tokens is needed")
    return int(value)


def resolve(provider: str, model: "str | None", env: "dict | None" = None) -> Target:
    """Check the configuration and build the request target. Raises Refused."""
    env = environment() if env is None else env
    provider = provider_from_env(provider, env)
    model = model or env.get(MODEL_ENV[provider]) or ""
    if not model:
        raise Refused(f"{provider} needs a model: {MODEL_ENV[provider]} or --model")
    _refuse_name("deployment" if provider == "azure-openai" else "model", model)
    limit = _max_output(provider, env)
    if provider == "azure-openai":
        endpoint = env.get("GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT") or ""
        u = urllib.parse.urlsplit(endpoint)
        host = (u.hostname or "").lower()
        if u.scheme != "https" or not host.endswith(AZURE_HOSTS) or u.path not in ("", "/") or u.query:
            raise Refused(f"endpoint {endpoint!r} refused: only an Azure OpenAI resource "
                          f"(https://<name>{AZURE_HOSTS[0]} or https://<name>{AZURE_HOSTS[1]}) is accepted")
        url = (f"https://{host}/openai/deployments/{urllib.parse.quote(model, safe='')}"
               f"/chat/completions?api-version={API_VERSION_AZURE}")
        return Target(provider, model, url, {"api-key": env.get("GOAT_TRANSLATE_AZURE_OPENAI_KEY") or ""}, limit)
    if provider == "vertex":
        if not GEMINI.match(model):
            raise Refused(f"model {model!r} refused: vertex accepts Gemini model ids (gemini-...) only")
        project = env.get("GOAT_TRANSLATE_VERTEX_PROJECT") or ""
        location = env.get("GOAT_TRANSLATE_VERTEX_LOCATION") or "global"
        if not LOCATION.match(location) or not re.match(r"^[a-z0-9-]+$", project or "-"):
            raise Refused(f"vertex project {project!r} / location {location!r} refused: plain ids only")
        host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
        url = (f"https://{host}/v1/projects/{project}/locations/{location}"
               f"/publishers/google/models/{model}:generateContent")
        return Target(provider, model, url,
                      {"Authorization": f"Bearer {env.get('GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN') or ''}"}, limit)
    if model.startswith("arn:") or model.split(".", 1)[0] in BEDROCK_GEO or "." not in model:
        raise Refused(f"model {model!r} refused: name the Bedrock model itself (<vendor>.<model>, as "
                      "Bedrock lists it), not an ARN or an inference profile")
    region = env.get("GOAT_TRANSLATE_BEDROCK_REGION") or ""
    if not LOCATION.match(region or "-"):
        raise Refused(f"bedrock region {region!r} refused")
    url = f"https://bedrock-runtime.{region}.amazonaws.com/model/{urllib.parse.quote(model, safe='')}/converse"
    return Target(provider, model, url,
                  {"Authorization": f"Bearer {env.get('GOAT_TRANSLATE_BEDROCK_API_KEY') or ''}"}, limit)


def request_body(t: Target, system: str, user: str) -> dict:
    if t.provider == "azure-openai":
        return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_completion_tokens": t.max_tokens}
    if t.provider == "vertex":
        return {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"maxOutputTokens": t.max_tokens}}
    return {"system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": user}]}],
            "inferenceConfig": {"maxTokens": t.max_tokens}}


def reply_text(t: Target, payload: dict) -> str:
    """The reply's text. Refused when the reply's model is Anthropic's or, on Azure
    OpenAI and Vertex, not reported; RuntimeError when the reply did not end normally."""
    reported = str(payload.get("model") or payload.get("modelVersion") or "").strip()
    if not reported and t.provider != "bedrock":
        raise Refused(f"{t.provider} reply refused: it names no model, so it cannot be checked ({REASON})")
    _refuse_name("reply from model", reported)
    if t.provider == "azure-openai":
        choice = (payload.get("choices") or [{}])[0]
        end = choice.get("finish_reason")
        text = (choice.get("message") or {}).get("content") or ""
    elif t.provider == "vertex":
        cand = (payload.get("candidates") or [{}])[0]
        end = cand.get("finishReason") or (payload.get("promptFeedback") or {}).get("blockReason")
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [])
    else:
        end = payload.get("stopReason")
        content = ((payload.get("output") or {}).get("message") or {}).get("content") or []
        text = "".join(p.get("text", "") for p in content)
    if end == CUT_OFF[t.provider]:
        raise RuntimeError(f"{t.provider} reply cut off at {t.max_tokens} output tokens ({end}); "
                           f"set {MAX_OUTPUT_ENV} higher if the model allows it")
    if end not in NORMAL_END[t.provider]:
        raise RuntimeError(f"{t.provider} reply did not end normally: {end or 'no end reason given'}")
    return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to a host resolve() never checked. With no new
    request the 3xx arrives as an HTTPError, which fails the request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post(url: str, headers: dict, body: bytes, timeout: int) -> dict:
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={**headers, "content-type": "application/json"})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("not a JSON object")
    return payload


# Replaced by the self-test's stub.
transport = _post


def _error_detail(e: urllib.error.HTTPError) -> str:
    try:
        return e.read().decode("utf-8", "replace")[:300]
    except (OSError, http.client.HTTPException):
        return "(the error body could not be read)"


def complete(t: Target, system: str, user: str, timeout: int = 180) -> str:
    """One request, retried on 429/5xx, a network error or an unreadable body (3
    attempts). A RuntimeError means this request failed; Refused means the run must stop."""
    body = json.dumps(request_body(t, system, user)).encode("utf-8")
    payload = None
    last_err = ""
    for attempt in range(1, 4):
        try:
            payload = transport(t.url, t.headers, body, timeout)
            break
        except urllib.error.HTTPError as e:
            detail = _error_detail(e)
            if e.code not in RETRY_CODES:
                raise RuntimeError(f"{t.provider} API {e.code}: {detail}")
            last_err = f"{e.code}: {detail}"
        except (OSError, http.client.HTTPException) as e:
            last_err = f"{type(e).__name__}: {getattr(e, 'reason', None) or e}"
        except ValueError as e:
            # The type only: http.client puts a malformed header, so the key, in its text.
            last_err = f"the reply could not be read as a JSON object ({type(e).__name__})"
        if attempt < 3:
            time.sleep(2 * attempt)
    if payload is None:
        raise RuntimeError(f"{t.provider}: 3 attempts failed: {last_err}")
    return reply_text(t, payload)


def _redirect_test(check) -> None:
    """Through the real _post: two local servers, the first answering 3xx to the second."""
    import http.server
    import threading
    reached = []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            reached.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"model": "gpt-4.1", "choices": [{"finish_reason": "stop", "message": {"content": "x"}}]}')
        do_POST = do_GET

        def log_message(self, *args):
            pass

    class Redirecting(Other):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.send_response(int(self.path.strip("/")))
            self.send_header("Location", f"http://127.0.0.1:{other.server_port}/")
            self.end_headers()

    other = http.server.HTTPServer(("127.0.0.1", 0), Other)
    first = http.server.HTTPServer(("127.0.0.1", 0), Redirecting)
    saved = {k: os.environ.get(k) for k in ("no_proxy", "NO_PROXY")}
    os.environ.update(no_proxy="127.0.0.1", NO_PROXY="127.0.0.1")
    for srv in (other, first):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for code in (301, 302, 303, 307, 308):
            t = Target("azure-openai", "m", f"http://127.0.0.1:{first.server_port}/{code}", {"api-key": "k"}, 10)
            try:
                complete(t, "s", "u", 10)
                said = ""
            except RuntimeError as e:
                said = str(e)
            check(f"API {code}" in said and not reached, f"a {code} redirect is not followed; the key goes nowhere else")
    finally:
        for srv in (other, first):
            srv.shutdown()
            srv.server_close()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def self_test() -> int:
    import io
    global transport
    ok = True

    def check(cond, what):
        nonlocal ok
        print(("ok    " if cond else "FAIL  ") + what)
        ok = ok and cond

    def refused(fn) -> bool:
        try:
            fn()
        except Refused:
            return True
        return False

    def failed(fn) -> str:
        try:
            fn()
        except RuntimeError as e:
            return str(e)
        return ""

    az = {"GOAT_TRANSLATE_AZURE_OPENAI_KEY": "k", "GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT": "https://r.openai.azure.com",
          "GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT": "gpt-4-1"}
    vx = {"GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN": "t", "GOAT_TRANSLATE_VERTEX_PROJECT": "p",
          "GOAT_TRANSLATE_VERTEX_MODEL": "gemini-test"}
    br = {"GOAT_TRANSLATE_BEDROCK_API_KEY": "b", "GOAT_TRANSLATE_BEDROCK_REGION": "us-east-1",
          "GOAT_TRANSLATE_BEDROCK_MODEL": "amazon.test-v1:0"}

    check(provider_from_env(None, {}) == "azure-openai", "azure-openai is the default provider")
    check(provider_from_env(None, {"GOAT_TRANSLATE_PROVIDER": "vertex"}) == "vertex",
          "GOAT_TRANSLATE_PROVIDER chooses the provider")
    check(refused(lambda: provider_from_env("anthropic")), "an anthropic provider is refused")
    for p, env, m in (("azure-openai", az, "claude-sonnet-5-5"), ("vertex", vx, "claude-sonnet-5-5"),
                      ("bedrock", br, "anthropic.claude-sonnet-4-5-v1:0"), ("bedrock", br, "Anthropic.X"),
                      ("azure-openai", az, "my-Claude-deployment")):
        check(refused(lambda: resolve(p, m, env)), f"{p} refuses model {m}")
    check(refused(lambda: resolve("azure-openai", None, {**az, "GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT": "claude"})),
          "a deployment named in the environment is checked too")
    for ep in ("https://r.services.ai.azure.com", "https://r.services.ai.azure.com/anthropic",
               "https://r.openai.azure.com/anthropic/v1", "http://r.openai.azure.com",
               "https://r.openai.azure.com.evil.example", "https://r.cognitiveservices.azure.com/models"):
        check(refused(lambda: resolve("azure-openai", None, {**az, "GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT": ep})),
              f"azure endpoint {ep} is refused")
    for m in ("arn:aws:bedrock:eu-central-1:1:application-inference-profile/x", "us.amazon.nova-pro-v1:0",
              "global.amazon.nova-pro-v1:0", "eu.meta.llama3-2-3b-instruct-v1:0", "nova"):
        check(refused(lambda: resolve("bedrock", m, br)), f"bedrock refuses {m}")
    for m in ("publishers/anthropic/models/x", "text-bison", "gemini-2.5-pro/../x"):
        check(refused(lambda: resolve("vertex", m, vx)), f"vertex refuses {m}")
    for p, env in (("azure-openai", az), ("vertex", vx), ("bedrock", br)):
        name = MODEL_ENV[p]
        check(missing_env(p, None, {}) == [*REQUIRED_ENV[p], f"{name} (or --model)"], f"missing {p} settings are named")
        no_model = {k: v for k, v in env.items() if k != name}
        check(missing_env(p, None, no_model) == [f"{name} (or --model)"] and refused(lambda: resolve(p, None, no_model)),
              f"{p} has no default model: {name} is named")
        check(missing_env(p, "m", no_model) == [], f"--model stands in for {name}")
        check(resolve(p, None, env).max_tokens == MAX_OUTPUT[p]
              and resolve(p, None, {**env, MAX_OUTPUT_ENV: "777"}).max_tokens == 777,
              f"{p} output limit: {MAX_OUTPUT[p]} unless set")
    for v in ("0", "-5", "many", "1e4"):
        check(refused(lambda: resolve("bedrock", None, {**br, MAX_OUTPUT_ENV: v})), f"output limit {v!r} is refused")

    seen = []
    replies = {
        "azure-openai": {"model": "gpt-4.1-2025-04-14", "choices": [{"finish_reason": "stop", "message": {"content": "az"}}]},
        "vertex": {"modelVersion": "gemini-test",
                   "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "v"}, {"text": "x"}]}}]},
        "bedrock": {"stopReason": "end_turn", "output": {"message": {"content": [{"text": "br"}]}}},
    }

    def stub(url, headers, body, timeout):
        seen.append((url, headers, json.loads(body)))
        return replies[current]
    try:
        transport = stub
        for current, env, want in (("azure-openai", az, "az"), ("vertex", vx, "vx"), ("bedrock", br, "br")):
            t = resolve(current, None, env)
            out = complete(t, "sys", "hello")
            url, headers, body = seen[-1]
            check(out == want, f"{current}: reply text read")
            if current == "azure-openai":
                check(url == "https://r.openai.azure.com/openai/deployments/gpt-4-1/chat/completions?api-version=2024-10-21"
                      and headers.get("api-key") == "k" and body["messages"][0] == {"role": "system", "content": "sys"}
                      and body["max_completion_tokens"] == 16384,
                      "azure-openai: request shape")
            elif current == "vertex":
                check(url == "https://aiplatform.googleapis.com/v1/projects/p/locations/global/publishers/google/models/gemini-test:generateContent"
                      and headers.get("Authorization") == "Bearer t" and body["contents"][0]["parts"][0]["text"] == "hello"
                      and body["generationConfig"] == {"maxOutputTokens": 16384},
                      "vertex: request shape, publisher google")
            else:
                check(url == "https://bedrock-runtime.us-east-1.amazonaws.com/model/amazon.test-v1%3A0/converse"
                      and headers.get("Authorization") == "Bearer b" and body["inferenceConfig"] == {"maxTokens": 5000},
                      "bedrock: request shape")
        good = dict(replies)

        def ask(p, env, reply):
            nonlocal current
            current, replies[p] = p, reply
            try:
                return complete(resolve(p, None, env), "s", "u")
            finally:
                replies[p] = good[p]

        def ending(p, reason):
            if p == "azure-openai":
                return {**good[p], "choices": [{**good[p]["choices"][0], "finish_reason": reason}]}
            if p == "vertex":
                return {**good[p], "candidates": [{**good[p]["candidates"][0], "finishReason": reason}]}
            return {**good[p], "stopReason": reason}

        for p, env, key in (("azure-openai", az, "model"), ("vertex", vx, "modelVersion")):
            check(refused(lambda: ask(p, env, {**good[p], key: "claude-sonnet-5-5"})),
                  f"{p}: a reply that reports an Anthropic model is refused")
            for none in (None, "", " "):
                check(refused(lambda: ask(p, env, {**good[p], key: none})),
                      f"{p}: a reply whose model is {none!r} is refused")
        for p, env, other in (("azure-openai", az, "content_filter"), ("vertex", vx, "SAFETY"),
                              ("bedrock", br, "guardrail_intervened")):
            said = failed(lambda: ask(p, env, ending(p, CUT_OFF[p])))
            check("cut off" in said and MAX_OUTPUT_ENV in said, f"{p}: a reply cut off at the limit is an error")
            check(other in failed(lambda: ask(p, env, ending(p, other))), f"{p}: a reply ended by {other} is an error")
            check("no end reason" in failed(lambda: ask(p, env, ending(p, None))), f"{p}: a reply with no end reason is an error")
        check("PROHIBITED_CONTENT" in failed(lambda: ask("vertex", vx, {
            "modelVersion": "gemini-test", "promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}})),
              "vertex: a blocked prompt is an error that names the reason")
        check(ask("bedrock", br, ending("bedrock", "stop_sequence")) == "br", "bedrock: stop_sequence is a normal end")

        calls = []

        def flaky(url, headers, body, timeout):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(url, 429, "busy", {}, io.BytesIO(b"slow down"))
            return {"model": "gpt-4.1", "choices": [{"finish_reason": "stop", "message": {"content": "after retry"}}]}
        transport = flaky
        sleep, time.sleep = time.sleep, lambda s: None
        try:
            check(complete(resolve("azure-openai", None, az), "s", "u") == "after retry" and len(calls) == 2,
                  "a 429 is retried")

            def bad(url, headers, body, timeout):
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b"bad request"))
            transport = bad
            try:
                complete(resolve("azure-openai", None, az), "s", "u")
                check(False, "a 400 raises at once")
            except RuntimeError as e:
                check("azure-openai API 400" in str(e), "a 400 raises at once")

            for exc in (http.client.RemoteDisconnected("gone"), http.client.IncompleteRead(b"x"),
                        ConnectionResetError("reset"), TimeoutError("slow"), ValueError("secret-in-text")):
                tries = []

                def broken(url, headers, body, timeout):
                    tries.append(1)
                    raise exc
                transport = broken
                said = failed(lambda: complete(resolve("azure-openai", None, az), "s", "u"))
                check("3 attempts failed" in said and len(tries) == 3 and "secret-in-text" not in said,
                      f"{type(exc).__name__} is retried, then fails this request only")
        finally:
            time.sleep = sleep
        transport = _post
        _redirect_test(check)
    finally:
        transport = _post
    print("model_provider self-test: " + ("ok" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        raise SystemExit(self_test())
    sys.exit(__doc__)

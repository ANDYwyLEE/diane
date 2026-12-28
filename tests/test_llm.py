"""diane.llm against a stub Chat Completions server on 127.0.0.1 and a fake Anthropic client: no real provider."""
import base64
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest
from pydantic import BaseModel, Field


from diane import llm  # noqa: E402

KEY = "sk-test-not-a-real-key-123456"


# Look-alikes of Diane's schemas (observer.Verdict, operator.Region / CameraReview), so these tests stand alone.
class Verdict(BaseModel):
    real: bool
    what: Literal["person", "animal", "light_change", "nothing_visible", "other"]
    label: str
    count: int
    severity: int
    confidence: float
    reason: str
    escalate: bool


class Region(BaseModel):
    x: float
    y: float
    w: float
    h: float


class Review(BaseModel):
    summary: str
    ignore: list[Region]
    sizes_only: Literal["look", "drop"]
    focus: Region = Field(description="where to look first")
    note: str | None = None


VERDICT = {"real": True, "what": "animal", "label": "고양이 1마리", "count": 1, "severity": 1,
           "confidence": 0.8, "reason": "연못가를 지나감", "escalate": False}


def completion(content, finish="stop", model="local-model", usage=None, refusal=None) -> dict:
    msg = {"role": "assistant", "content": content}
    if refusal:
        msg["refusal"] = refusal
    return {"id": "x", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "finish_reason": finish, "message": msg}],
            "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20}}


class Stub:
    """A Chat Completions server answering from a list: (status, dict or bytes)."""

    def __init__(self, answers: list):
        self.answers = list(answers)
        self.requests: list[dict] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                stub.requests.append({"path": self.path, "headers": dict(self.headers),
                                      "body": json.loads(self.rfile.read(n))})
                status, out = stub.answers.pop(0) if stub.answers else (500, b"no more answers")
                raw = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stub():
    made = []

    def make(*answers):
        s = Stub(list(answers))
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


@pytest.fixture
def pics(tmp_path):
    jpg = tmp_path / "sheet.jpg"
    jpg.write_bytes(b"\xff\xd8\xff jpeg bytes")
    png = tmp_path / "zoom.PNG"
    png.write_bytes(b"\x89PNG png bytes")
    return jpg, png


def openai_model(s: Stub, **cfg) -> llm.Model:
    return llm.Model({"provider": "openai", "model": "local-model", "base_url": s.url + "/", **cfg})


# -- schema

def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _assert_strict(s: dict):
    for node in _walk(s):
        if "properties" in node:
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
        if "$ref" in node:
            assert len(node) == 1, node     # strict mode refuses siblings beside a $ref
        assert node.get("default", 0) is not None


def test_strict_schema_lookalikes():
    s = llm.strict_schema(Verdict)
    _assert_strict(s)
    assert s["properties"]["what"]["enum"] == ["person", "animal", "light_change", "nothing_visible", "other"]
    assert s["required"] == list(Verdict.model_fields)

    r = llm.strict_schema(Review)
    _assert_strict(r)
    assert r["$defs"]["Region"]["additionalProperties"] is False
    assert r["$defs"]["Region"]["required"] == ["x", "y", "w", "h"]
    assert r["properties"]["ignore"]["items"] == {"$ref": "#/$defs/Region"}        # $defs / $ref kept
    assert r["properties"]["focus"]["required"] == ["x", "y", "w", "h"]            # $ref with a sibling inlined
    assert r["properties"]["focus"]["description"] == "where to look first"
    assert r["properties"]["sizes_only"]["enum"] == ["look", "drop"]
    assert "note" in r["required"]
    assert "default" not in r["properties"]["note"]
    # the pydantic schema itself is not changed
    assert "additionalProperties" not in Review.model_json_schema()


def test_strict_schema_of_diane_schemas():
    try:
        from diane.operator import CameraReview, EpisodeSummary, Verification
        from diane.observer import Verdict as RealVerdict
    except Exception as e:      # the other modules may be mid-change
        pytest.skip(f"diane's schemas do not import now: {e}")
    for schema in (RealVerdict, Verification, EpisodeSummary, CameraReview):
        _assert_strict(llm.strict_schema(schema))


def test_parts():
    assert llm.text("hi") == {"type": "text", "text": "hi"}
    assert llm.image(Path("/a/b.jpg")) == {"type": "image", "path": str(Path("/a/b.jpg"))}


# -- OpenAI-compatible

def test_openai_body_schema_mode(stub, pics, monkeypatch):
    jpg, png = pics
    monkeypatch.setenv("DIANE_TEST_KEY", KEY)
    usage = {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 400}}
    s = stub((200, completion(json.dumps(VERDICT), model="served-model", usage=usage)))
    m = openai_model(s, api_key_env="DIANE_TEST_KEY", price=[1.0, 2.0])
    r = m.ask("You are a filter.", [llm.text("Camera: x"), llm.image(jpg), llm.image(png)], Verdict)

    assert isinstance(r.parsed, Verdict) and r.parsed.label == "고양이 1마리"
    assert r.model == "served-model"
    assert r.usage == llm.Usage(input_tokens=600, output_tokens=50, cache_read_input_tokens=400)
    assert r.cost == pytest.approx((600 * 1.0 + 400 * 0.1 + 50 * 2.0) / 1e6)
    assert r.ms >= 0

    (req,) = s.requests
    assert req["path"] == "/v1/chat/completions"
    assert req["headers"]["Authorization"] == f"Bearer {KEY}"
    b = req["body"]
    assert b["model"] == "local-model"
    assert b["max_tokens"] == 4096 and "max_completion_tokens" not in b
    assert b["messages"][0] == {"role": "system", "content": "You are a filter."}
    user = b["messages"][1]
    assert user["role"] == "user"
    assert user["content"][0] == {"type": "text", "text": "Camera: x"}
    assert user["content"][1]["image_url"]["url"] == \
        "data:image/jpeg;base64," + base64.standard_b64encode(jpg.read_bytes()).decode()
    assert user["content"][2]["image_url"]["url"].startswith("data:image/png;base64,")
    rf = b["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "Verdict" and rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"] == llm.strict_schema(Verdict)
    assert "reasoning_effort" not in b and "temperature" not in b


def test_a_key_from_a_file_for_a_service_that_sees_no_variable(stub, monkeypatch, tmp_path):
    monkeypatch.delenv("DIANE_TEST_KEY", raising=False)
    f = tmp_path / "openai.key"
    f.write_text(KEY + "\n", encoding="utf-8")
    s = stub(*[(200, completion(json.dumps(VERDICT)))] * 2)
    openai_model(s, api_key_env="DIANE_TEST_KEY", api_key_file=str(f)).ask("sys", [llm.text("q")], Verdict)
    monkeypatch.setenv("DIANE_TEST_KEY", "of-the-shell")
    openai_model(s, api_key_env="DIANE_TEST_KEY", api_key_file=str(f)).ask("sys", [llm.text("q")], Verdict)
    assert [r["headers"]["Authorization"] for r in s.requests] == [f"Bearer {KEY}", "Bearer of-the-shell"]
    monkeypatch.delenv("DIANE_TEST_KEY")
    f.unlink()
    with pytest.raises(llm.AskError, match="api_key_file"):
        openai_model(s, api_key_file=str(f)).ask("sys", [llm.text("q")], Verdict)


def test_openai_no_key_no_authorization(stub, monkeypatch):
    monkeypatch.delenv("DIANE_UNSET_KEY", raising=False)
    s = stub((200, completion(json.dumps(VERDICT))), (200, completion(json.dumps(VERDICT))))
    openai_model(s, api_key_env="DIANE_UNSET_KEY").ask("sys", [llm.text("q")], Verdict)
    openai_model(s).ask("sys", [llm.text("q")], Verdict)
    assert all("Authorization" not in r["headers"] for r in s.requests)


@pytest.mark.parametrize("mode", ["object", "prompt"])
def test_openai_schema_in_prompt(stub, mode):
    s = stub((200, completion(json.dumps(VERDICT))))
    m = openai_model(s, json_mode=mode, max_tokens=512, max_tokens_field="max_completion_tokens",
                     reasoning_effort="low", temperature=0.2, extra={"seed": 7, "top_p": 0.9})
    m.ask("You are a filter.", [llm.text("q")], Verdict)
    b = s.requests[0]["body"]
    system = b["messages"][0]["content"]
    assert system.startswith("You are a filter.") and "JSON schema" in system
    assert json.dumps(llm.strict_schema(Verdict), ensure_ascii=False) in system
    if mode == "object":
        assert b["response_format"] == {"type": "json_object"}
    else:
        assert "response_format" not in b
    assert b["max_completion_tokens"] == 512 and "max_tokens" not in b
    assert b["reasoning_effort"] == "low" and b["temperature"] == 0.2
    assert b["seed"] == 7 and b["top_p"] == 0.9


@pytest.mark.parametrize("answer", [
    "```json\n" + json.dumps(VERDICT) + "\n```",
    "```\n" + json.dumps(VERDICT) + "\n```",
    "<think>a cat, I think</think>\nHere it is: " + json.dumps(VERDICT, ensure_ascii=False) + " Done.",
])
def test_openai_wrapped_answer_parses(stub, answer):
    s = stub((200, completion(answer)))
    assert openai_model(s).ask("sys", [llm.text("q")], Verdict).parsed.count == 1


def test_openai_retry_once(stub):
    bad = dict(VERDICT)
    del bad["severity"]
    s = stub((200, completion(json.dumps(bad))), (200, completion(json.dumps(VERDICT))))
    r = openai_model(s).ask("sys", [llm.text("q")], Verdict)
    assert r.parsed.severity == 1
    assert r.usage.input_tokens == 200 and r.usage.output_tokens == 40      # both calls counted
    first, second = (q["body"]["messages"] for q in s.requests)
    assert len(first) == 2 and len(second) == 4
    assert second[2] == {"role": "assistant", "content": json.dumps(bad)}
    assert second[3]["role"] == "user" and "severity" in second[3]["content"]
    assert "only the JSON object" in second[3]["content"]


def test_openai_two_bad_answers_raise(stub):
    s = stub((200, completion("not json at all")), (200, completion('{"real": "maybe"}')))
    with pytest.raises(RuntimeError, match="after a retry") as e:
        openai_model(s, price=[1.0, 1.0]).ask("sys", [llm.text("q")], Verdict)
    assert len(s.requests) == 2
    assert isinstance(e.value, llm.AskError)
    assert e.value.usage.input_tokens == 200 and e.value.cost == pytest.approx(240 / 1e6)


def test_openai_http_error_hides_key(stub, monkeypatch):
    monkeypatch.setenv("DIANE_TEST_KEY", KEY)
    s = stub((500, f"internal error for key {KEY}".encode()))
    with pytest.raises(RuntimeError) as e:
        openai_model(s, api_key_env="DIANE_TEST_KEY", retries=0).ask("sys", [llm.text("q")], Verdict)
    msg = str(e.value)
    assert "500" in msg and "internal error" in msg
    assert KEY not in msg and KEY not in repr(e.value)
    assert len(s.requests) == 1


def test_openai_retries_passing_fault(stub, monkeypatch):
    slept = []
    monkeypatch.setattr(llm, "_sleep", slept.append)
    s = stub((503, b"loading model"), (200, completion(json.dumps(VERDICT))))
    assert openai_model(s).ask("sys", [llm.text("q")], Verdict).parsed.real
    assert len(s.requests) == 2 and slept == [0.5]
    s = stub((400, b"bad request"))
    with pytest.raises(RuntimeError, match="HTTP 400"):
        openai_model(s).ask("sys", [llm.text("q")], Verdict)
    assert len(s.requests) == 1       # a client error is not asked again


def test_openai_cannot_reach(monkeypatch):
    monkeypatch.setattr(llm, "_sleep", lambda s: None)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    m = llm.Model({"provider": "openai", "model": "m", "base_url": f"http://127.0.0.1:{port}/v1"})
    with pytest.raises(RuntimeError, match="cannot reach"):
        m.ask("sys", [llm.text("q")], Verdict)


@pytest.mark.parametrize("answer, match", [
    (completion("", finish="content_filter"), "content_filter"),
    (completion(None, refusal="I can't help with that."), "refused"),
    (completion("   ", finish="length"), "empty answer"),
    ({"error": {"message": "model not found"}}, "model not found"),
])
def test_openai_no_answer_raises(stub, answer, match):
    s = stub((200, answer))
    with pytest.raises(RuntimeError, match=match):
        openai_model(s).ask("sys", [llm.text("q")], Verdict)
    assert len(s.requests) == 1


# -- cost

def test_cost():
    u = llm.Usage(input_tokens=1_000_000, output_tokens=1_000_000, cache_read_input_tokens=1_000_000,
                  cache_creation_input_tokens=1_000_000)
    assert llm.cost("claude-haiku-5-5", u) == pytest.approx(0.10 + 0.50 + 0.01 + 0.125)
    assert llm.cost("claude-opus-5-5", llm.Usage(input_tokens=2_000_000)) == pytest.approx(8.0)
    assert llm.cost("claude-opus-5-5-20261201", llm.Usage(output_tokens=1_000_000)) == pytest.approx(20.0)
    assert llm.cost("claude-haiku-5-5", u, price=(1.0, 2.0)) == pytest.approx(1.0 + 2.0 + 0.1 + 1.25)
    assert llm.cost("claude-haiku-5-5", u, price=[1.0, 2.0]) == pytest.approx(4.35)
    assert llm.cost("qwen3-vl:8b", u) == 0.0
    assert llm.cost("qwen3-vl:8b", llm.Usage(input_tokens=500_000), price=(0.2, 0.0)) == pytest.approx(0.1)


def test_local_model_is_free(stub):
    s = stub((200, completion(json.dumps(VERDICT), model="qwen3-vl:8b")))
    r = llm.Model({"provider": "openai", "model": "qwen3-vl:8b", "base_url": s.url}).ask(
        "sys", [llm.text("q")], Verdict)
    assert r.cost == 0.0 and r.model == "qwen3-vl:8b"


def test_settings_checked():
    with pytest.raises(ValueError):
        llm.Model({"provider": "gemini", "model": "x"})
    with pytest.raises(ValueError):
        llm.Model({"provider": "openai"})
    with pytest.raises(ValueError):
        llm.Model({"provider": "openai", "model": "x", "json_mode": "xml"})
    with pytest.raises(ValueError):
        llm.Model({"provider": "openai", "model": "x", "max_tokens_field": "tokens"})
    m = llm.Model({"model": "claude-haiku-5-5"})
    assert m.provider == "anthropic" and m.name == "claude-haiku-5-5" and m.max_tokens == 4096


# -- Anthropic, with a fake client

class FakeMessages:
    def __init__(self, resp):
        self.resp = resp
        self.calls: list[dict] = []

    def parse(self, **kw):
        self.calls.append(kw)
        return self.resp


def fake_client(resp):
    return SimpleNamespace(messages=FakeMessages(resp), beta=SimpleNamespace(messages=FakeMessages(resp)))


def anthropic_resp(parsed, model="claude-haiku-5-5", stop="end_turn", **usage):
    u = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": None, **usage}
    return SimpleNamespace(stop_reason=stop, parsed_output=parsed, model=model, usage=SimpleNamespace(**u))


def test_anthropic_blocks_and_effort(pics):
    jpg, png = pics
    v = Verdict(**VERDICT)
    c = fake_client(anthropic_resp(v))
    m = llm.Model({"model": "claude-haiku-5-5", "effort": "low"}, client=c)
    r = m.ask("You are a filter.", [llm.text("Camera: x"), llm.image(jpg), llm.image(png)], Verdict)

    assert r.parsed is v and r.model == "claude-haiku-5-5"
    assert r.usage == llm.Usage(input_tokens=1000, output_tokens=100)
    assert r.cost == pytest.approx((1000 * 0.10 + 100 * 0.50) / 1e6)
    assert c.beta.messages.calls == []
    (kw,) = c.messages.calls
    assert kw["model"] == "claude-haiku-5-5" and kw["max_tokens"] == 4096
    assert kw["system"] == [{"type": "text", "text": "You are a filter."}]
    assert kw["output_config"] == {"effort": "low"}
    assert kw["output_format"] is Verdict
    assert "timeout" not in kw          # the SDK's own unless the settings give one
    (msg,) = kw["messages"]
    assert msg["role"] == "user"
    text_block, jpg_block, png_block = msg["content"]
    assert text_block == {"type": "text", "text": "Camera: x"}
    assert jpg_block == {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                     "data": base64.standard_b64encode(jpg.read_bytes()).decode()}}
    assert png_block["source"]["media_type"] == "image/png"


def test_anthropic_no_effort_and_timeout():
    c = fake_client(anthropic_resp(Verdict(**VERDICT)))
    llm.Model({"model": "claude-haiku-5-5", "timeout": 30, "max_tokens": 1000}, client=c).ask(
        "sys", [llm.text("q")], Verdict)
    (kw,) = c.messages.calls
    assert "output_config" not in kw and kw["timeout"] == 30 and kw["max_tokens"] == 1000


def test_anthropic_fallbacks_cost_by_answering_model():
    out = Verdict(**VERDICT)
    c = fake_client(anthropic_resp(out, model="claude-opus-4-8", cache_creation_input_tokens=1000))
    m = llm.Model({"model": "claude-opus-5-5", "effort": "medium", "fallbacks": True, "max_tokens": 16000,
                   "price": [4.0, 20.0]}, client=c)
    r = m.ask("sys", [llm.text("q")], Verdict)
    assert c.messages.calls == []
    (kw,) = c.beta.messages.calls
    assert kw["betas"] == ["server-side-fallback-2026-07-01"] and kw["fallbacks"] == "default"
    assert kw["model"] == "claude-opus-5-5" and kw["max_tokens"] == 16000
    assert kw["output_config"] == {"effort": "medium"} and kw["output_format"] is Verdict
    assert r.model == "claude-opus-4-8"
    assert r.cost == pytest.approx((1000 * 5.0 + 1000 * 5.0 * 1.25 + 100 * 25.0) / 1e6)
    assert r.usage.cache_creation_input_tokens == 1000 and r.usage.cache_read_input_tokens == 0


def test_anthropic_own_price_for_own_model():
    c = fake_client(anthropic_resp(Verdict(**VERDICT), model="claude-haiku-5-5"))
    r = llm.Model({"model": "claude-haiku-5-5", "price": [1.0, 1.0]}, client=c).ask("s", [llm.text("q")], Verdict)
    assert r.cost == pytest.approx(1100 / 1e6)


@pytest.mark.parametrize("resp", [
    anthropic_resp(None, stop="refusal"),
    anthropic_resp(Verdict(**VERDICT), stop="refusal"),
    anthropic_resp(None, stop="max_tokens"),
])
def test_anthropic_no_answer_raises(resp):
    m = llm.Model({"model": "claude-haiku-5-5"}, client=fake_client(resp))
    with pytest.raises(RuntimeError, match="no answer") as e:
        m.ask("sys", [llm.text("q")], Verdict)
    assert e.value.usage.input_tokens == 1000 and e.value.cost > 0


def test_anthropic_client_made_lazily(monkeypatch):
    import anthropic
    made = []

    def factory():
        made.append(1)
        return fake_client(anthropic_resp(Verdict(**VERDICT)))
    monkeypatch.setattr(anthropic, "Anthropic", factory)
    m = llm.Model({"model": "claude-haiku-5-5"})
    assert made == []
    m.ask("sys", [llm.text("q")], Verdict)
    m.ask("sys", [llm.text("q")], Verdict)
    assert made == [1]


def test_unknown_part_refused():
    m = llm.Model({"model": "claude-haiku-5-5"}, client=fake_client(anthropic_resp(Verdict(**VERDICT))))
    with pytest.raises(ValueError):
        m.ask("sys", [{"type": "audio", "path": "x.wav"}], Verdict)


# --- claude-code: the owner's Claude subscription through a fake `claude` -------------------------------------------

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
msg = json.loads(sys.stdin.readline())
assert args[:2] == ["-p", "--input-format"] and "--json-schema" in args and "--tools" in args
assert "ANTHROPIC_API_KEY" not in os.environ
open(os.environ["FAKE_SEEN"], "w").write(json.dumps({"args": args, "msg": msg,
    "system": open(args[args.index("--system-prompt-file") + 1]).read()}))
mode = os.environ.get("FAKE_MODE", "ok")
used = float(os.environ.get("FAKE_USED", "0.4"))
print(json.dumps({"type": "system", "apiKeySource": "none"}))
print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "isUsingOverage": False,
      "unifiedWindows": {"seven_day": {"utilization": used}, "five_hour": {"utilization": used / 2}}}}))
sys.stdout.flush()
if mode == "killed":                       # Diane stopping: the call is ended by a signal before its result
    import signal
    os.kill(os.getpid(), signal.SIGTERM)
elif mode == "crash":
    sys.exit("Error: something broke")
elif mode == "silent":                     # a line that takes the question and gives nothing back
    import time
    time.sleep(60)
elif mode in ("offline", "busy"):          # claude's own tries: no answer at all, or an answer that it is full
    for n in range(1, 6):
        print(json.dumps({"type": "system", "subtype": "api_retry", "attempt": n, "max_retries": 10,
                          "error_status": None if mode == "offline" else 529, "error": "unknown"}), flush=True)
    if mode == "offline":
        import time
        time.sleep(60)
elif mode == "login":
    sys.exit("Invalid API key. Please run /login")
if mode in ("gave-up", "gave-up-once"):   # Claude Code's own tries to fit the schema ran out
    n = os.environ["FAKE_SEEN"] + ".calls"
    calls = int(open(n).read()) + 1 if os.path.exists(n) else 1
    open(n, "w").write(str(calls))
    if mode == "gave-up" or calls == 1:
        print(json.dumps({"type": "result", "subtype": "error_max_structured_output_retries", "is_error": True,
                          "usage": {"input_tokens": 3, "output_tokens": 900}, "modelUsage": {"claude-haiku-5-5": {}}}))
        sys.exit(0)
if mode == "limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude usage limit reached. Your limit will reset at 3pm"}))
elif mode == "markup":                     # the model's call markup left at the end of the text
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output":
                      {"answer": "a heron on the bank.</answer>\n</invoke>\n", "count": 1},
                      "usage": {"input_tokens": 3, "output_tokens": 40}, "modelUsage": {"claude-haiku-5-5": {}}}))
else:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output":
                      {"answer": "a heron", "count": 1}, "total_cost_usd": 0.002,
                      "usage": {"input_tokens": 3, "output_tokens": 40, "cache_read_input_tokens": 900,
                                "cache_creation_input_tokens": 100}, "modelUsage": {"claude-haiku-5-5": {}}}))
'''


class Bird(BaseModel):
    answer: str
    count: int


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("the stand-in claude is a script with a #! line; Windows runs Claude Code's claude.exe")
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE, encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("FAKE_SEEN", str(tmp_path / "seen.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-reach-claude-code")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(llm, "QUOTA", {"info": None, "at": 0.0, "list_usd": 0.0, "calls": 0})
    return exe


class Stand:
    """A fallback model that records being asked."""
    name, provider = "stand", "anthropic"

    def __init__(self):
        self.asked = 0

    def ask(self, system, content, schema):
        self.asked += 1
        return llm.Reply(schema(answer="from the API", count=0), llm.Usage(), 0.001, 1, "stand")


def test_claude_code_asks_a_fresh_claude_with_the_picture_and_the_schema(fake_claude, tmp_path):
    import json as _json
    pic = tmp_path / "p.jpg"
    pic.write_bytes(b"\xff\xd8\xff\xe0pic\xff\xd9")
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "effort": "low",
                   "command": str(fake_claude)})
    r = m.ask("You look at cameras.", [llm.text("what bird?"), llm.image(str(pic))], Bird)
    assert r.parsed == Bird(answer="a heron", count=1) and r.cost == 0.0 and r.model == "claude-haiku-5-5"
    assert r.usage.cache_read_input_tokens == 900
    seen = _json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen["system"] == "You look at cameras."
    assert [b["type"] for b in seen["msg"]["message"]["content"]] == ["text", "image"]
    assert seen["args"][seen["args"].index("--effort") + 1] == "low"
    assert llm.quota_used() == pytest.approx(0.4) and llm.QUOTA["list_usd"] == pytest.approx(0.002)
    assert not list((tmp_path / ".cache" / "diane" / "claude-code").glob("*.txt"))   # the prompt file is gone


def test_claude_code_leaves_the_subscription_near_its_limit_for_the_fallback(fake_claude, monkeypatch):
    stand = Stand()
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude),
                   "quota_stop": 0.85})
    m.fallback = stand
    monkeypatch.setenv("FAKE_USED", "0.9")
    assert m.ask("s", [llm.text("q")], Bird).parsed.answer == "a heron"     # the first answer tells the quota
    assert m.ask("s", [llm.text("q")], Bird).parsed.answer == "from the API" and stand.asked == 1


def test_claude_code_at_its_limit_falls_back_or_fails(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "limit")
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude),
                   "fallback": {"provider": "anthropic", "model": "claude-haiku-5-5"}})
    stand = Stand()
    m.fallback = stand
    assert m.ask("s", [llm.text("q")], Bird).parsed.answer == "from the API"
    m.fallback = None
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert e.value.unavailable and e.value.cost == 0.0


@pytest.mark.parametrize("mode, unavailable", [("killed", False), ("crash", False), ("login", True)])
def test_claude_code_without_an_answer_falls_back_only_when_refused(fake_claude, monkeypatch, mode, unavailable):
    """A call ended by Diane's stop is no refusal, though the stream already told the rate limit (12-18 09:10: it went
    to the API); claude's own words of the sign-in are."""
    monkeypatch.setenv("FAKE_MODE", mode)
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude)})
    stand = Stand()
    m.fallback = stand
    if unavailable:
        assert m.ask("s", [llm.text("q")], Bird).parsed.answer == "from the API" and stand.asked == 1
        return
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert not e.value.unavailable and stand.asked == 0
    assert ("signal 15" in str(e.value)) == (mode == "killed")


def test_claude_code_markup_left_at_the_end_of_a_text_is_cut_off(fake_claude, monkeypatch):
    """11 of 4,175 first looks from 12-17 to 12-20 had a reason that ended in the small model's own call markup (the
    field's closing tag or the parameter's, then the call's): kept in the ledger, the day's page and messages."""
    monkeypatch.setenv("FAKE_MODE", "markup")
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude)})
    assert m.ask("s", [llm.text("what bird?")], Bird).parsed == Bird(answer="a heron on the bank.", count=1)


CLOSE = "</"            # written apart: a tool that reads this file must not meet such a tag whole


@pytest.mark.parametrize("text, left", [
    (f"a heron.{CLOSE}parameter>\n{CLOSE}invoke>\n", "a heron."),
    (f"a heron.{CLOSE}answer>\n", "a heron."),
    (f"a heron. {CLOSE}antml:parameter> {CLOSE}antml:invoke>{CLOSE}antml:function_calls>", "a heron."),
    (f"a heron.{CLOSE}b>", f"a heron.{CLOSE}b>"),                                   # another tag: the text's own
    (f"the tag {CLOSE}invoke> stood in the page", f"the tag {CLOSE}invoke> stood in the page"),   # not at the end
    (f"a heron.{CLOSE}count>", f"a heron.{CLOSE}count>"),                           # another field's name
    ("a heron.\n", "a heron.\n"),                                                  # nothing to cut: untouched
    ("x > y", "x > y"),
])
def test_without_markup_cuts_only_the_calls_own_closing_tags_at_the_end(text, left):
    b = Bird(answer=text, count=2)
    got = llm.without_markup(b)
    assert got == Bird(answer=left, count=2) and (got is b) == (text == left)


def test_claude_code_that_could_not_fit_its_answer_is_asked_once_more(fake_claude, monkeypatch, tmp_path, caplog):
    """6 of 2,777 first looks from 12-17 to 12-19 ended in Claude Code's `error_max_structured_output_retries`, and
    each was a look lost. That one failure is asked again, once; a second one fails as before, and the fallback is
    not for it (the subscription did not refuse)."""
    import logging
    calls = lambda: int((tmp_path / "seen.json.calls").read_text())
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude)})
    stand = Stand()
    m.fallback = stand
    monkeypatch.setenv("FAKE_MODE", "gave-up-once")
    with caplog.at_level(logging.INFO, logger="diane"):
        assert m.ask("s", [llm.text("q")], Bird).parsed == Bird(answer="a heron", count=1)
    assert calls() == 2 and stand.asked == 0
    assert len([r for r in caplog.records if "asked once more" in r.getMessage()]) == 1
    (tmp_path / "seen.json.calls").unlink()
    monkeypatch.setenv("FAKE_MODE", "gave-up")
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert calls() == 2 and stand.asked == 0 and not e.value.unavailable
    assert llm.GAVE_UP in str(e.value) and e.value.usage.output_tokens == 900


@pytest.mark.parametrize("mode, words", [("offline", "no network"), ("silent", "no answer in 1 s")])
def test_claude_code_without_a_network_is_ended_soon_and_can_be_asked_later(fake_claude, monkeypatch, mode, words):
    """Claude Code tries for three minutes by itself: with no answer of any kind it is ended at the fourth try, and
    one that says nothing at the time set for it."""
    monkeypatch.setenv("FAKE_MODE", mode)
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude),
                   "timeout": 1 if mode == "silent" else 30})
    m.fallback = Stand()
    t = time.monotonic()
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert time.monotonic() - t < 15 and words in str(e.value)
    assert e.value.later and not e.value.unavailable and m.fallback.asked == 0


def test_claude_code_that_gets_through_after_tries_answers(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "busy")
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude)})
    assert m.ask("s", [llm.text("q")], Bird).parsed.answer == "a heron"


def test_a_question_nobody_answered_can_be_asked_later_and_one_answered_badly_not(fake_claude, monkeypatch, stub):
    class APIConnectionError(Exception):
        pass

    def client(error):
        def parse(**kw):
            raise error
        return type("C", (), {"messages": type("M", (), {"parse": staticmethod(parse)})})()
    m = llm.Model({"model": "claude-haiku-5-5"}, client=client(APIConnectionError("no route")))
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert e.value.later
    m = llm.Model({"model": "claude-haiku-5-5"}, client=client(ValueError("a bad question")))
    with pytest.raises(ValueError):
        m.ask("s", [llm.text("q")], Bird)
    m = llm.Model({"provider": "openai", "model": "x", "base_url": "http://127.0.0.1:9/v1", "retries": 0})
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert e.value.later

    monkeypatch.setenv("FAKE_MODE", "limit")            # the subscription is at its limit and the fallback has no key
    m = llm.Model({"provider": "claude-code", "model": "claude-haiku-5-5", "command": str(fake_claude)})
    m.fallback = llm.Model({"model": "claude-haiku-5-5"}, client=client(TypeError("no key")))
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert e.value.later and not e.value.spared and "no key" in str(e.value)
    monkeypatch.setattr(llm, "quota_used", lambda: 0.9)  # not at its limit, but at the part left to others
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert e.value.later and e.value.spared
    monkeypatch.setenv("FAKE_MODE", "crash")
    m.fallback = None
    with pytest.raises(llm.AskError) as e:
        m.ask("s", [llm.text("q")], Bird)
    assert not e.value.later

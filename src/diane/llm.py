"""The models Diane asks, behind one small interface: Claude through Anthropic's API, Claude through the owner's
Claude subscription (Claude Code's headless `claude -p`), or any server that speaks OpenAI's Chat Completions (OpenAI
itself, Ollama, vLLM, llama.cpp's server, LM Studio). Each role (first look, second look, episode summary, review)
names its model in the settings; the code that asks does not care which one answers.

Content goes in as neutral parts (`text`, `image`) and is turned into each provider's blocks here. Answers are
pydantic models: Anthropic's structured outputs make them; for the others the JSON schema goes into the request
(`json_mode`), and an answer that does not fit is sent back once with what was wrong.
"""
from __future__ import annotations

import base64
import copy
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

log = logging.getLogger("diane")
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens (input, output), first-party API, prompts up to 100K tokens.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
}

PROVIDERS = ("anthropic", "openai", "claude-code")
JSON_MODES = ("schema", "object", "prompt")
MAX_TOKENS_FIELDS = ("max_tokens", "max_completion_tokens")

_MEDIA = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}   # anything else is sent as JPEG
# The statuses Anthropic's SDK retries too, so both providers ride out the same passing faults.
_RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}
_THINK = re.compile(r"<think>.*?</think>", re.S)
_FENCE = re.compile(r"```(?:json)?[ \t]*\n?(.*?)\n?[ \t]*```", re.S | re.I)
_sleep = time.sleep    # tests replace it

# What the Claude subscription said last (Claude Code's rate_limit_event), shared by every claude-code model: the
# account's windows are shared with the owner's other Claude sessions.
QUOTA: dict = {"info": None, "at": 0.0, "list_usd": 0.0, "calls": 0}
# Claude Code tries a request ten times by itself, for three minutes in all, whatever is wrong. One that got no answer
# of any kind (its api_retry event names no HTTP status: no network, or this one destination out of reach) is ended at
# this try, about 5 s after the first.
UNANSWERED_TRIES = 4
_LIMIT_WORDS = re.compile(r"limit|quota|429|overloaded|log ?in|logged|oauth|credential|authenticat", re.I)


def quota_used() -> float | None:
    """The fullest of the subscription's windows (0..1), 1.0 when it is at its limit or in paid overage; None
    before the first answer."""
    info = QUOTA["info"]
    if not info:
        return None
    if info.get("status") not in (None, "allowed", "allowed_warning") or info.get("isUsingOverage"):
        return 1.0
    used = [float(w.get("utilization") or 0) for w in (info.get("unifiedWindows") or {}).values()]
    if info.get("utilization") is not None:
        used.append(float(info["utilization"]))
    return max(used) if used else 0.0


def text(s: str) -> dict:
    return {"type": "text", "text": s}


def image(path) -> dict:
    """A picture by its file; JPEG unless the suffix says PNG (or WebP, GIF)."""
    return {"type": "image", "path": str(path)}


@dataclass
class Usage:
    input_tokens: int = 0                   # input not read from a cache
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def __add__(self, o: Usage) -> Usage:
        return Usage(self.input_tokens + o.input_tokens, self.output_tokens + o.output_tokens,
                     self.cache_read_input_tokens + o.cache_read_input_tokens,
                     self.cache_creation_input_tokens + o.cache_creation_input_tokens)


@dataclass
class Reply:
    parsed: BaseModel        # an instance of the schema asked for
    usage: Usage
    cost: float              # USD
    ms: int
    model: str               # the model that answered (a server-side fallback may answer for Claude)


# A model's own call markup, left at the end of a text it filled in: a first look's reason ended
# "...</reason>\n</invoke>\n" or "...</parameter>\n</invoke>\n" in 11 of 4,175 looks of the first site (a small model
# through Claude Code), and from there it came into the day's page and into messages.
MARKUP = "parameter|invoke|function_calls"


def without_markup(parsed: BaseModel) -> BaseModel:
    """The answer with that markup cut off the end of its texts: closing tags of the call's own kind or of the
    field's own name, and nothing but those to the end. A tag anywhere else, or of another name, stays."""
    cut = {}
    for name in type(parsed).model_fields:
        v = getattr(parsed, name, None)
        if isinstance(v, str) and v.rstrip().endswith(">"):
            w = re.sub(rf"(?:\s*</(?:antml:)?(?:{MARKUP}|{re.escape(name)})>)+\s*$", "", v)
            if w != v:
                cut[name] = w
    return parsed.model_copy(update=cut) if cut else parsed


def fields_so_far(text: str) -> dict:
    """The fields of a JSON object that is still being written, those whose value is whole. Behind a number a comma or
    the closing brace must stand: it could go on (Claude Code hands each value on when the next one is written)."""
    out, dec, i = {}, json.JSONDecoder(), text.find("{") + 1
    if not i:
        return out
    try:
        while True:
            while text[i] in " \t\r\n,":
                i += 1
            key, i = dec.raw_decode(text, i)
            while text[i] in " \t\r\n:":
                i += 1
            value, i = dec.raw_decode(text, i)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                out[key] = value
            while text[i] in " \t\r\n":
                i += 1
            if text[i] not in ",}":
                return out
            out[key] = value
    except (ValueError, IndexError):
        return out


# Claude Code's result when its own tries to fit the answer to the schema ran out. Seen in 6 of 2,777 first looks
# (2026-12-17 to 12-19), each of them a look lost; the same question asked again is answered.
GAVE_UP = "error_max_structured_output_retries"


class AskError(RuntimeError):
    unavailable = False      # claude-code: the subscription refused (a limit, the sign-in): the fallback may answer
    later = False            # nobody answered (no network, the service away or full, the subscription at its limit):
                             # the same question can be asked again when that is over (src/diane/outage.py)
    spared = False           # claude-code: not asked, to leave the subscription's rest to others (quota_stop)

    """A model gave no usable answer. What the failed call used is kept, so the spend can still be counted."""

    def __init__(self, reason: str, usage: Usage | None = None, cost: float = 0.0, model: str = ""):
        super().__init__(reason)
        self.usage = usage or Usage()
        self.cost = cost
        self.model = model


def _later(e: AskError) -> AskError:
    e.later = True
    return e


def _known(model: str) -> str | None:
    """The PRICES key for a model id, a dated id ("...-20261101") priced as its family."""
    if model in PRICES:
        return model
    base = re.sub(r"-\d{8}$", "", model or "")
    return base if base in PRICES else None


def cost(model: str, usage: Usage, price: tuple[float, float] | None = None) -> float:
    """What a reply cost in USD (cache reads at a tenth of the input price, cache writes at 1.25 times). A price
    given (the owner's setting) wins; a model with no known price (a local one) costs nothing."""
    p = price or PRICES.get(_known(model) or "")
    if not p:
        return 0.0
    pin, pout = float(p[0]), float(p[1])
    return (usage.input_tokens * pin + usage.cache_read_input_tokens * pin * 0.1
            + usage.cache_creation_input_tokens * pin * 1.25 + usage.output_tokens * pout) / 1e6


def strict_schema(schema: type[BaseModel]) -> dict:
    """The model's JSON schema as strict structured outputs want it: every object closed (additionalProperties
    false) with all its properties required. $defs and $ref stay; a $ref with keys beside it is inlined."""
    root = copy.deepcopy(schema.model_json_schema())
    return _strict(root, root)


def _strict(node, root: dict):
    if not isinstance(node, dict):
        return node
    for key in ("$defs", "definitions"):
        for sub in (node.get(key) or {}).values():
            _strict(sub, root)
    if node.get("type") == "object" or "properties" in node:
        if not isinstance(node.get("additionalProperties"), dict):   # a dict[str, X] keeps its value schema
            node["additionalProperties"] = False
        if "properties" in node:
            node["required"] = list(node["properties"])
            for sub in node["properties"].values():
                _strict(sub, root)
    if isinstance(node.get("items"), dict):
        _strict(node["items"], root)
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for sub in node.get(key) or []:
            _strict(sub, root)
    if isinstance(node.get("allOf"), list) and len(node["allOf"]) == 1:
        only = node.pop("allOf")[0]
        node.update({**only, **node})
    if "default" in node and node["default"] is None:
        del node["default"]     # every property is required anyway
    if "$ref" in node and len(node) > 1:
        # Strict mode refuses a $ref with siblings (a description, say): put the target in its place.
        target = root
        for part in node.pop("$ref").removeprefix("#/").split("/"):
            target = target[part]
        merged = {**copy.deepcopy(target), **node}
        node.clear()
        node.update(merged)
        _strict(node, root)
    return node


def _schema_prompt(schema: type[BaseModel]) -> str:
    return ("Answer with one JSON object and nothing else (no prose, no code fence). It must fit this JSON schema, "
            "with every property present:\n" + json.dumps(strict_schema(schema), ensure_ascii=False))


def _read_image(path: str) -> tuple[str, str]:
    p = Path(path)
    return _MEDIA.get(p.suffix.lower(), "image/jpeg"), base64.standard_b64encode(p.read_bytes()).decode()


def _anthropic_block(part: dict) -> dict:
    if part.get("type") == "text":
        return {"type": "text", "text": part["text"]}
    if part.get("type") == "image" and "path" in part:
        media, data = _read_image(part["path"])
        return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}
    raise ValueError(f"unknown content part {part.get('type')!r}")


def _openai_part(part: dict) -> dict:
    if part.get("type") == "text":
        return {"type": "text", "text": part["text"]}
    if part.get("type") == "image" and "path" in part:
        media, data = _read_image(part["path"])
        return {"type": "image_url", "image_url": {"url": f"data:{media};base64,{data}"}}
    raise ValueError(f"unknown content part {part.get('type')!r}")


def _usage_anthropic(u) -> Usage:
    return Usage(*(int(getattr(u, k, 0) or 0) for k in
                   ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")))


def _usage_openai(u) -> Usage:
    if not isinstance(u, dict):
        return Usage()
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    # OpenAI counts cached tokens inside prompt_tokens; Usage keeps them apart, as Anthropic does.
    return Usage(input_tokens=max(0, int(u.get("prompt_tokens") or 0) - cached),
                 output_tokens=int(u.get("completion_tokens") or 0), cache_read_input_tokens=cached)


def _json_text(answer: str) -> str:
    """The JSON object in an answer, without a reasoning model's <think> part, a ```json fence or words around."""
    s = _THINK.sub("", answer).strip()
    m = _FENCE.search(s)
    if m:
        s = m.group(1).strip()
    if not s.startswith("{") and "{" in s and "}" in s:
        s = s[s.index("{"):s.rindex("}") + 1]
    return s


def _problem(e: ValidationError) -> str:
    parts = []
    for err in e.errors()[:4]:
        loc = ".".join(str(x) for x in err.get("loc") or ())
        parts.append(f"{loc}: {err['msg']}" if loc else err["msg"])
    more = e.error_count() - 4
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


def _excerpt(raw: bytes, key: str | None) -> str:
    s = " ".join(raw[:300].decode("utf-8", "replace").split())
    return s.replace(key, "***") if key else s


class Model:
    """One model for one role, made from its settings:

    provider        "anthropic" (default) or "openai" (any Chat Completions server)
    model           the model's id (required)
    effort          Anthropic's output effort, sent only when set
    max_tokens      4096 by default
    price           [input, output] USD per million tokens; else PRICES; else free (a local model)
    timeout         seconds; for "openai" 120 by default, for "anthropic" the SDK's own unless set
    fallbacks       anthropic: true asks with the server-side fallback beta (another Claude may answer)
    base_url        openai: "https://api.openai.com/v1" by default (Ollama: "http://localhost:11434/v1")
    api_key_env     openai: the environment variable holding the key; none, or unset: no Authorization header
    api_key_file    openai, anthropic: a file holding the key (a service sees no variable of your shell); the variable
                    goes first where it is set
    json_mode       openai: "schema" (strict json_schema), "object" (json_object, schema in the system prompt)
                    or "prompt" (schema in the system prompt only), for servers that know less
    max_tokens_field  openai: "max_tokens" or "max_completion_tokens" (OpenAI's newer models)
    reasoning_effort, temperature   openai: sent only when set
    extra           openai: merged into the request body
    retries         openai: tries again after a passing fault (connection refused, 429, 5xx), 2 by default
    command         claude-code: the claude command ("claude" on PATH, else ~/.local/bin/claude)
    quota_stop      claude-code: past this part of the subscription's fullest window (0.85 by default), or in paid
                    overage, the role asks its fallback instead (the owner's other Claude sessions share the quota)
    fallback        claude-code: the role's model when the subscription cannot answer, e.g. {provider =
                    "anthropic", model = "claude-haiku-5-5"}; none: such a question fails
    """

    def __init__(self, cfg: dict, client=None):
        cfg = dict(cfg or {})
        self.provider: str = cfg.get("provider") or "anthropic"
        if self.provider not in PROVIDERS:
            raise ValueError(f"unknown provider {self.provider!r} (one of {', '.join(PROVIDERS)})")
        self.name: str = cfg.get("model") or ""
        if not self.name:
            raise ValueError("a model needs its id (model)")
        self.effort: str | None = cfg.get("effort") or None
        self.max_tokens = int(cfg.get("max_tokens") or 4096)
        price = cfg.get("price")
        self.price: tuple[float, float] | None = (float(price[0]), float(price[1])) if price else None
        self.timeout: float | None = float(cfg["timeout"]) if cfg.get("timeout") is not None else None
        self.fallbacks = bool(cfg.get("fallbacks", False))
        self.base_url: str = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        self.api_key_env: str | None = cfg.get("api_key_env") or None
        self.api_key_file: str | None = cfg.get("api_key_file") or None
        self.json_mode: str = cfg.get("json_mode") or "schema"
        if self.json_mode not in JSON_MODES:
            raise ValueError(f"unknown json_mode {self.json_mode!r} (one of {', '.join(JSON_MODES)})")
        self.max_tokens_field: str = cfg.get("max_tokens_field") or "max_tokens"
        if self.max_tokens_field not in MAX_TOKENS_FIELDS:
            raise ValueError(f"unknown max_tokens_field {self.max_tokens_field!r}")
        self.reasoning_effort: str | None = cfg.get("reasoning_effort") or None
        self.temperature: float | None = cfg.get("temperature")
        self.extra: dict = dict(cfg.get("extra") or {})
        self.retries = max(0, int(cfg.get("retries", 2)))
        self.command: str = os.path.expanduser(cfg.get("command") or shutil.which("claude") or   # else the installer's
                                               ("~/.local/bin/claude.exe" if os.name == "nt" else "~/.local/bin/claude"))
        self.quota_stop = float(cfg.get("quota_stop", 0.85))
        fb = cfg.get("fallback")
        self.fallback: Model | None = Model(fb) if isinstance(fb, dict) and fb.get("model") else None
        self._client = client
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"Model({self.provider}:{self.name})"

    def ask(self, system: str, content: list[dict], schema: type[BaseModel], soon=None) -> Reply:
        """One question, one answer that fits schema. AskError (a RuntimeError) when there is none.
        soon: called with the answer's whole fields (a dict) each time one more of them is there, while the rest is
        still being written; claude-code alone streams its answer so, with another provider it is never called."""
        t = time.monotonic()
        if self.provider == "claude-code":
            used = quota_used()
            if self.fallback and used is not None and used >= self.quota_stop:
                self._say(f"the subscription is {used:.0%} full (stop at {self.quota_stop:.0%}): "
                          f"{self.fallback.provider}:{self.fallback.name} answers for {self.name}")
                try:
                    return self._ask_fallback(system, content, schema)
                except AskError as e:
                    e.spared = True
                    raise
            for again in (True, False):
                try:
                    parsed, usage, model = self._ask_claude_code(system, content, schema, soon)
                    break
                except AskError as e:
                    if self.fallback and e.unavailable:
                        self._say(f"the subscription refused ({str(e)[:120]}): {self.fallback.provider}:"
                                  f"{self.fallback.name} answers for {self.name}")
                        return self._ask_fallback(system, content, schema)
                    if not (again and GAVE_UP in str(e)):
                        raise
                    log.info("%s: Claude Code could not fit its answer to the form (%s): asked once more",
                             self.name, GAVE_UP)
            # the subscription: no money per question (its list price is kept in QUOTA["list_usd"])
            return Reply(without_markup(parsed), usage, 0.0, int((time.monotonic() - t) * 1000), model)
        if self.provider == "anthropic":
            parsed, usage, model = self._ask_anthropic(system, content, schema)
        else:
            parsed, usage, model = self._ask_openai(system, content, schema)
        return Reply(without_markup(parsed), usage, self._cost(model, usage), int((time.monotonic() - t) * 1000),
                     model)

    def _ask_fallback(self, system: str, content: list[dict], schema: type[BaseModel]) -> Reply:
        """The fallback's answer. When it has none either (no key set, no network), the question can be asked again
        once the subscription answers."""
        try:
            return self.fallback.ask(system, content, schema)
        except AskError as e:
            raise _later(e)
        except Exception as e:
            raise _later(AskError(f"{self.fallback.provider}: {type(e).__name__}: {str(e)[:160]}",
                                  model=self.fallback.name)) from None

    _said: dict = {}

    def _say(self, text: str) -> None:
        """A fallback note in the log, at most once in ten minutes per model."""
        if time.time() - Model._said.get(self.name, 0) > 600:
            Model._said[self.name] = time.time()
            log.warning("llm: %s", text)

    # -- Claude Code (the owner's Claude subscription)
    def _ask_claude_code(self, system: str, content: list[dict], schema: type[BaseModel], soon=None):
        """One fresh `claude -p`: the question as one streamed user message (pictures as base64 blocks), the system
        prompt and the schema given, no tools, no MCP servers, no settings, hooks or CLAUDE.md (an empty working
        folder), nothing kept. Every question starts clean."""
        work = Path(os.path.expanduser("~/.cache/diane/claude-code"))
        work.mkdir(parents=True, exist_ok=True)
        message = {"type": "user", "message": {"role": "user", "content": [_anthropic_block(p) for p in content]}}
        with tempfile.NamedTemporaryFile("w", dir=work, suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write(system)
            sysfile = f.name
        args = [self.command, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--model", self.name, "--tools", "", "--strict-mcp-config", "--no-session-persistence",
                "--setting-sources", "", "--system-prompt-file", sysfile,
                "--json-schema", json.dumps(strict_schema(schema))]
        if self.effort:
            args += ["--effort", self.effort]
        if soon is not None:
            args += ["--include-partial-messages"]
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        env.update(DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        try:
            p, retried = self._run_claude(args, json.dumps(message) + "\n", work, env, soon)
        except subprocess.TimeoutExpired:
            raise _later(self._fail(f"claude-code: no answer in {self.timeout or 180:.0f} s", Usage(),
                                    self.name)) from None
        except ConnectionError as e:
            raise _later(self._fail(f"claude-code: {e}", Usage(), self.name)) from None
        except OSError as e:
            err = self._fail(f"claude-code: cannot run {self.command}: {e.strerror or e}", Usage(), self.name)
            err.unavailable = True
            raise err from None
        finally:
            Path(sysfile).unlink(missing_ok=True)
        result = None
        for line in p.stdout.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("type") == "rate_limit_event" and isinstance(r.get("rate_limit_info"), dict):
                QUOTA.update(info=r["rate_limit_info"], at=time.time())
            elif r.get("type") == "result":
                result = r
        if result is None:
            tail = (p.stderr or p.stdout).strip().splitlines()
            if p.returncode is not None and p.returncode < 0:     # killed (Diane stopping): no refusal, no fallback
                raise self._fail(f"claude-code: stopped by signal {-p.returncode}", Usage(), self.name)
            err = self._fail("claude-code: " + (tail[-1][:200] if tail else f"exit {p.returncode}"), Usage(),
                             self.name)
            # what claude says of a limit or the sign-in: its error words, not the stream's own events (each answer
            # streams a rate_limit_event, which is no refusal: a stopped call was once taken for one, 12-18)
            said = (p.stderr or "").strip().splitlines()[-3:] + [ln for ln in p.stdout.splitlines()[-3:]
                                                                  if not ln.lstrip().startswith("{")]
            err.unavailable = err.later = bool(_LIMIT_WORDS.search(" ".join(said)))
            raise err
        u = result.get("usage") or {}
        usage = Usage(int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
                      int(u.get("cache_read_input_tokens") or 0), int(u.get("cache_creation_input_tokens") or 0))
        model = next(iter(result.get("modelUsage") or {}), self.name)
        QUOTA["list_usd"] += float(result.get("total_cost_usd") or 0)
        QUOTA["calls"] += 1
        if result.get("is_error") or result.get("subtype") != "success":
            text = str(result.get("result") or result.get("subtype") or "error")
            err = AskError(f"claude-code: {text[:200]}", usage, 0.0, model)
            err.unavailable = bool(_LIMIT_WORDS.search(text))
            err.later = err.unavailable or retried        # its own tries were used up
            raise err
        data = result.get("structured_output")
        if data is None:
            try:
                data = json.loads(_json_text(str(result.get("result") or "")))
            except ValueError:
                raise AskError("claude-code: the answer is not JSON", usage, 0.0, model) from None
        try:
            return schema.model_validate(data), usage, model
        except ValidationError as e:
            raise AskError(f"claude-code: the answer does not fit: {_problem(e)}", usage, 0.0, model) from None

    @staticmethod
    def _fields(soon):
        """What reads Claude Code's streamed lines and calls soon with the answer's fields as they become whole. The
        answer to a --json-schema is the input of a tool call; a second call (the first did not fit) begins anew."""
        state = {"text": "", "n": 0}

        def read(line: str) -> None:
            if '"stream_event"' not in line:
                return
            try:
                ev = json.loads(line).get("event") or {}
            except (ValueError, AttributeError):
                return
            if ev.get("type") == "content_block_start":
                state.update(text="", n=0)
            delta = ev.get("delta") or {}
            if delta.get("type") != "input_json_delta":
                return
            state["text"] += delta.get("partial_json") or ""
            got = fields_so_far(state["text"])
            if len(got) > state["n"]:
                state["n"] = len(got)
                try:
                    soon(got)
                except Exception as e:                       # the answer itself is read all the same
                    log.warning("llm: what was to be done with a part of the answer failed: %s", e)
        return read

    def _run_claude(self, args: list[str], message: str, work, env: dict, soon=None):
        """One run of Claude Code, its output read as it comes: (the finished process with its stdout and stderr,
        whether it had to try a request again). subprocess.TimeoutExpired when it takes too long, ConnectionError when
        its requests get no answer at all (UNANSWERED_TRIES)."""
        limit = self.timeout or 180
        p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="replace", cwd=work, env=env)
        late, err = threading.Event(), []

        def write():
            try:
                with p.stdin:
                    p.stdin.write(message)
            except (OSError, ValueError):            # it ended before it had read all: its own words say why
                pass

        def out_of_time():
            late.set()
            p.kill()
        helpers = [threading.Thread(target=write, daemon=True),
                   threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)]
        timer = threading.Timer(limit, out_of_time)
        timer.daemon = True
        for h in (*helpers, timer):
            h.start()
        lines, retried, unanswered = [], False, 0
        read = self._fields(soon) if soon is not None else None
        try:
            for line in p.stdout:
                if read is not None:
                    read(line)
                lines.append(line)
                if '"api_retry"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("type") == "system" and r.get("subtype") == "api_retry":
                    retried = True
                    unanswered = 0 if r.get("error_status") else unanswered + 1
                    if unanswered >= UNANSWERED_TRIES:
                        p.kill()
                        break
            p.wait()
        finally:
            timer.cancel()
            if p.poll() is None:
                p.kill()
                p.wait()
            for h in helpers:
                h.join(5)
            p.stdout.close()
            p.stderr.close()
        if late.is_set():
            raise subprocess.TimeoutExpired(args, limit)
        if unanswered >= UNANSWERED_TRIES:
            raise ConnectionError(f"no answer to {unanswered} requests (no network, or the API is out of reach)")
        return subprocess.CompletedProcess(args, p.returncode, "".join(lines), "".join(err)), retried

    def _cost(self, model: str, usage: Usage) -> float:
        # The owner's price is for the model they named; a known model that answered in its place has its own.
        own = model == self.name or _known(model) is None
        return cost(model, usage, self.price if own else None)

    def _fail(self, reason: str, usage: Usage, model: str) -> AskError:
        return AskError(reason, usage, 0.0 if self.provider == "claude-code" else self._cost(model, usage), model)

    def _key(self, env: str | None) -> str | None:
        key = (os.environ.get(env) or "").strip() if env else ""
        if key or not self.api_key_file:
            return key or None
        try:
            with open(os.path.expanduser(self.api_key_file), encoding="utf-8-sig") as f:
                return f.read().strip() or None
        except OSError as e:
            raise AskError(f"api_key_file {self.api_key_file}: {e.strerror}", model=self.name) from None

    # -- Anthropic
    def _anthropic_client(self):
        with self._lock:
            if self._client is None:
                import anthropic    # only Claude's roles need the SDK
                # the owner's `ant auth login` profile, ANTHROPIC_API_KEY, or the key in api_key_file
                key = self._key("ANTHROPIC_API_KEY") if self.api_key_file else None
                self._client = anthropic.Anthropic(**({"api_key": key} if key else {}))
            return self._client

    def _ask_anthropic(self, system: str, content: list[dict], schema: type[BaseModel]):
        client = self._anthropic_client()
        kw: dict = {"model": self.name, "max_tokens": self.max_tokens,
                    "system": [{"type": "text", "text": system}],
                    "messages": [{"role": "user", "content": [_anthropic_block(p) for p in content]}],
                    "output_format": schema}
        if self.effort:
            kw["output_config"] = {"effort": self.effort}
        if self.timeout is not None:
            kw["timeout"] = self.timeout
        try:
            if self.fallbacks:
                resp = client.beta.messages.parse(betas=[FALLBACK_BETA], fallbacks="default", **kw)
            else:
                resp = client.messages.parse(**kw)
        except Exception as e:            # the SDK has tried again by then: no connection, no answer, or a full service
            if type(e).__name__ in ("APIConnectionError", "APITimeoutError") or \
                    getattr(e, "status_code", None) in _RETRY_STATUS | {529}:
                raise _later(AskError(f"{type(e).__name__}: {str(e)[:160]}", model=self.name)) from None
            raise
        usage = _usage_anthropic(getattr(resp, "usage", None))
        model = getattr(resp, "model", None) or self.name
        stop = getattr(resp, "stop_reason", None)
        parsed = getattr(resp, "parsed_output", None)
        if stop == "refusal" or parsed is None:
            raise self._fail(f"no answer from {model} (stop_reason {stop})", usage, model)
        return parsed, usage, model

    # -- OpenAI-compatible
    def _ask_openai(self, system: str, content: list[dict], schema: type[BaseModel]):
        if self.json_mode != "schema":
            system = system + "\n\n" + _schema_prompt(schema)
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": [_openai_part(p) for p in content]}]
        body: dict = {"model": self.name, "messages": messages, self.max_tokens_field: self.max_tokens}
        if self.json_mode == "schema":
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "schema": strict_schema(schema), "strict": True}}
        elif self.json_mode == "object":
            body["response_format"] = {"type": "json_object"}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if self.temperature is not None:
            body["temperature"] = self.temperature
        body.update(self.extra)
        usage = Usage()
        for attempt in range(2):
            data = self._post(body)
            usage = usage + _usage_openai(data.get("usage"))
            model = data.get("model") or self.name
            choices = data.get("choices") or []
            if not choices:
                why = f": {str(data['error'])[:200]}" if data.get("error") else ""
                raise self._fail(f"no choices in the answer from {model}{why}", usage, model)
            finish = choices[0].get("finish_reason")
            msg = choices[0].get("message") or {}
            if finish == "content_filter":
                raise self._fail(f"{model} filtered its answer (finish_reason content_filter)", usage, model)
            if msg.get("refusal"):
                raise self._fail(f"{model} refused: {str(msg['refusal'])[:200]}", usage, model)
            answer = msg.get("content")
            if isinstance(answer, list):    # some servers answer in parts
                answer = "".join(p.get("text", "") for p in answer if isinstance(p, dict))
            answer = (answer or "").strip()
            if not answer:
                raise self._fail(f"empty answer from {model} (finish_reason {finish})", usage, model)
            try:
                return schema.model_validate_json(_json_text(answer)), usage, model
            except ValidationError as e:
                problem = _problem(e)
            if attempt:
                cut = " (cut off at max tokens)" if finish == "length" else ""
                raise self._fail(f"{model}'s answer does not fit {schema.__name__} after a retry{cut}: {problem}",
                                 usage, model)
            messages += [{"role": "assistant", "content": answer},
                         {"role": "user", "content": f"That answer could not be used: {problem}. Reply again with "
                                                     "only the JSON object that fits the schema, nothing before or "
                                                     "after it."}]
        raise AssertionError("unreachable")

    def _post(self, body: dict) -> dict:
        url = self.base_url + "/chat/completions"
        u = urllib.parse.urlsplit(url)
        where = f"{u.hostname}:{u.port}" if u.port else str(u.hostname)
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "diane"}
        key = self._key(self.api_key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        timeout = self.timeout or 120.0
        data = json.dumps(body, ensure_ascii=False).encode()
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read()
                break
            except urllib.error.HTTPError as e:
                excerpt = _excerpt(e.read() or b"", key)
                if e.code in _RETRY_STATUS and attempt < self.retries:
                    _sleep(_backoff(attempt, e.headers.get("Retry-After") if e.headers else None))
                    continue
                err = AskError(f"HTTP {e.code} from {where}: {excerpt}", model=self.name)
                err.later = e.code in _RETRY_STATUS
                raise err from None
            except (urllib.error.URLError, OSError) as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, TimeoutError):    # a slow model stays slow: asking again only waits longer
                    raise _later(AskError(f"no answer from {where} within {timeout:g} s", model=self.name)) from None
                if attempt < self.retries:
                    _sleep(_backoff(attempt, None))
                    continue
                raise _later(AskError(f"cannot reach {where}: {reason}", model=self.name)) from None
        try:
            out = json.loads(raw)
        except ValueError:
            raise AskError(f"not JSON from {where}: {_excerpt(raw, key)}", model=self.name) from None
        if not isinstance(out, dict):
            raise AskError(f"not a JSON object from {where}: {_excerpt(raw, key)}", model=self.name)
        return out


def _backoff(attempt: int, retry_after: str | None) -> float:
    try:
        return min(30.0, max(0.0, float(retry_after)))
    except (TypeError, ValueError):
        return 0.5 * 2 ** attempt

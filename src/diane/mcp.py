"""`diane mcp`: what Diane knows, as the read-only tools of an MCP server (Model Context Protocol), so that the
owner's own agent (in a terminal, a desktop app, a chat bot) can ask her what happened. The standard library alone.

It speaks newline-delimited JSON-RPC on standard input and output: an app on this computer starts it as its own
process; nothing but messages goes to standard output, log lines go to standard error, and it ends when standard
input ends. Both eras of the protocol are spoken, as by Sara's `sara mcp`: a request whose `_meta` names its version
(2026-07-28: stateless, `server/discover`) is answered by itself, and `initialize` begins the handshake of the
versions before (2025-11-25 back to 2024-11-05). Tools alone: no resources, prompts, sessions or sampling.

`answer()` takes one message and the request's HTTP headers (None on standard input), so that an HTTP door can
answer the same later. Each tool is a function of read.py, the same that `diane COMMAND --json` prints; a reply
that is not ok is a tool result with isError."""
from __future__ import annotations

import base64
import json
import os
import sys
import time

from . import read

MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SUPPORTED = MODERN + LEGACY
NO_HEADER = "2025-03-26"
TTL_MS = 3_600_000                  # how long a client may keep the tool list (it changes with Diane's version alone)
IMAGE_BYTES = 1_000_000             # a JPEG larger than this is not sent as an image block (as Sara's)

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_SERVER = "io.modelcontextprotocol/serverInfo"
SERVER = {"name": "diane", "title": "Diane", "version": "0.1.0"}

PARSE_ERROR, INVALID_REQUEST, NO_METHOD, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022

INSTRUCTIONS = (
    "Diane watches security cameras through Sara: a small model takes a first look at each motion event (real or "
    "false, what, severity 0 nothing real, 1 routine, 2 of interest, 3 urgent), and what goes on for a while is one "
    "episode. These tools only read what she recorded. Ask diane_episodes first for what happened; diane_episode "
    "for one with its picture. Camera ids are Sara's ids: a live picture or a clip comes from Sara's own tools "
    "(`sara look ID`, or `sara mcp`).")

CAMERA = {"type": "string", "description": "A camera id (Sara's)."}
SINCE = {"type": "string", "description": "From when: " + read.WHEN_TEXT + "."}
ALSO = {"since": ["number"]}     # taken besides the schema's type (a reply's `t`)


def _limit(default, most):
    return {"type": "integer", "minimum": 1, "maximum": most, "default": default,
            "description": f"At most this many, the newest (default {default})."}


TOOLS = [
    {"name": "diane_status", "title": "Diane today",
     "description": "Today at a glance: whether Diane's watcher and session run, events by status, first looks "
                    "and real ones per camera, episodes, second looks, money spent against the day's budget, the "
                    "cameras she watches and those she skips.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "diane_episodes", "title": "What happened",
     "description": "What happened, one episode per happening (a flock feeding for 30 minutes is one), oldest first: "
                    "camera, family (real, or false: light, rain, wind), start and last moment, events, looks, "
                    "severity, label, report, status (open or closed), verified (a second look checked it), files, "
                    "picture (its newest sheet, or null). "
                    "Default: those that began today.",
     "inputSchema": {"type": "object", "properties": {
         "day": {"type": "string", "description": "YYYY-MM-DD, today or yesterday (default today)."},
         "since": SINCE, "camera": CAMERA,
         "min_severity": {"type": "integer", "minimum": 0, "maximum": 3, "description": "Only this severity or more."},
         "family": {"type": "string", "enum": ["real", "false"], "description": "Only real things, or only false causes."},
         "limit": _limit(*read.LIMITS["episodes"])}, "additionalProperties": False}},
    {"name": "diane_episode", "title": "One episode",
     "description": "One episode by id: all its fields, its first looks with the operator's second looks, and the "
                    "picture that shows it (the sheet of stills across it) as an image.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "integer", "minimum": 1, "description": "The episode's id (from diane_episodes)."}},
         "required": ["id"], "additionalProperties": False}},
    {"name": "diane_looks", "title": "The newest looks",
     "description": "The newest first looks, oldest first: real or false, what, label, count, severity, "
                    "confidence, reason, the second look if one was taken, picture paths.",
     "inputSchema": {"type": "object", "properties": {
         "camera": CAMERA, "since": SINCE,
         "real_only": {"type": "boolean", "default": False, "description": "Only looks that found something real."},
         "limit": _limit(*read.LIMITS["looks"])}, "additionalProperties": False}},
    {"name": "diane_policy", "title": "What the site says about a camera",
     "description": "A camera's policy (ignored and watched regions, filters, the first look's instructions and "
                    "severity guide) and the owner's notes about it; without a camera, every camera in short.",
     "inputSchema": {"type": "object", "properties": {"camera": CAMERA}, "additionalProperties": False}},
    {"name": "diane_rules", "title": "How looks and messages are weighed",
     "description": "How a second look and a message are weighed: the operator's rules, the site in its owner's "
                    "words, the quiet hours and the language.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]
for _t in TOOLS:
    _t["annotations"] = {"title": _t["title"], "readOnlyHint": True, "openWorldHint": False}
NAMES = [t["name"] for t in TOOLS]


class Fault(Exception):
    """A JSON-RPC error: its code, message and data, and the HTTP status that goes with it over HTTP."""
    def __init__(self, code, message, data=None, status=200):
        super().__init__(message)
        self.code, self.message, self.data, self.status = code, message, data, status


class State:
    """What a door remembers between messages: on standard input the version `initialize` chose."""
    def __init__(self, version=None):
        self.version = version


# ---------------------------------------------------------------------- the tools

def jpeg(path):
    """A JPEG as an image block -> (block, None), or (None, the note that says why it is not sent)."""
    if not str(path).lower().endswith((".jpg", ".jpeg")):
        return None, "The picture is not a JPEG: it is not sent."
    try:
        with open(path, "rb") as f:
            data = f.read(IMAGE_BYTES + 1)
    except OSError as e:
        return None, f"The picture could not be read: {e.strerror or e}."
    if len(data) > IMAGE_BYTES:
        return None, f"The picture is larger than an image block here ({IMAGE_BYTES} bytes): it is not sent."
    if data[:2] != b"\xff\xd8":
        return None, "The picture is not a JPEG: it is not sent."
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"}, None


def run(name, args):
    """A tool's reply (read.py's), its arguments checked against its schema."""
    tool = TOOLS[NAMES.index(name)]
    props = tool["inputSchema"]["properties"]
    other = sorted(set(args) - set(props))
    if other:
        return read.failure("bad_parameter", f"{name} takes {', '.join(props) or 'no arguments'}; not "
                                             f"{', '.join(o[:30] for o in other)}.")
    for key in tool["inputSchema"].get("required", []):
        if args.get(key) is None:
            return read.failure("bad_parameter", f"{name} needs `{key}`.")
    for key, v in args.items():
        kind = props[key].get("type")
        kinds = [kind] + ALSO.get(key, [])
        ok = v is None or any({"string": isinstance(v, str), "boolean": isinstance(v, bool),
                               "integer": isinstance(v, int) and not isinstance(v, bool),
                               "number": isinstance(v, (int, float)) and not isinstance(v, bool)}[k] for k in kinds)
        if not ok:
            return read.failure("bad_parameter", f"`{key}` is {' or '.join(kinds)}.")
    if name == "diane_status":
        return read.status()
    if name == "diane_episodes":
        return read.episodes(**args)
    if name == "diane_episode":
        return read.episode(args["id"])
    if name == "diane_looks":
        return read.looks(args.get("camera"), args.get("since"), bool(args.get("real_only")), args.get("limit"))
    if name == "diane_policy":
        return read.policy(args.get("camera"))
    return read.rules()


def call_tool(params):
    """tools/call -> its result; an unknown tool or arguments that are no object are protocol errors (Fault)."""
    name, args = params.get("name"), params.get("arguments")
    if name not in NAMES:
        raise Fault(INVALID_PARAMS, f"Unknown tool: {str(name)[:60]}; the tools are {', '.join(NAMES)}.")
    args = {} if args is None else args
    if not isinstance(args, dict):
        raise Fault(INVALID_PARAMS, f"The arguments of {name} are a JSON object.")
    reply = run(name, args)
    content = []
    if name == "diane_episode" and reply.get("ok") and reply.get("picture"):
        block, note = jpeg(reply["picture"])
        if block:
            content.append(block)
        else:
            reply["notes"] = list(reply.get("notes") or []) + [note]
    elif name == "diane_episode" and reply.get("ok"):
        reply["notes"] = list(reply.get("notes") or []) + [
            "No picture of this episode is on the disk now (pictures are kept for some days; a short episode may "
            "have none). `sara look` with its camera and its start moment may still show it."]
    if name == "diane_rules" and reply.get("ok"):
        content.append({"type": "text", "text": reply["text"]})
        structured = {k: v for k, v in reply.items() if k != "text"}
    else:
        structured = reply
        content.append({"type": "text", "text": json.dumps(reply, ensure_ascii=False)})
    return {"content": content, "structuredContent": structured, "isError": not reply.get("ok")}


# ---------------------------------------------------------------------- the protocol

def _header(headers, name):
    """A header's value (None without it), the Base64 form (`=?base64?...?=`) decoded."""
    v = headers.get(name)
    if v is not None and v.startswith("=?base64?") and v.endswith("?=") and len(v) > 11:
        try:
            return base64.b64decode(v[9:-2], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise Fault(HEADER_MISMATCH, f"{name} is not Base64 of UTF-8.", status=400) from None
    return v


def _unsupported(version):
    return Fault(UNSUPPORTED_VERSION, "Unsupported protocol version",
                 {"supported": list(SUPPORTED), "requested": str(version)[:40]}, status=400)


def _version(method, params, state, headers):
    """The protocol version of a request -> (version, modern): from its `_meta` (2026-07-28 and after), else from
    the handshake (standard input) or the MCP-Protocol-Version header (HTTP)."""
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    asked = meta.get(META_VERSION)
    if asked is not None:
        if asked not in SUPPORTED:
            raise _unsupported(asked)
        if not isinstance(meta.get(META_CAPS), dict):
            raise Fault(INVALID_PARAMS, f"The request's _meta has no {META_CAPS}.", status=400)
        if headers is not None:
            for name, body in (("MCP-Protocol-Version", asked), ("Mcp-Method", method)) + (
                    (("Mcp-Name", params.get("name")),) if method == "tools/call" else ()):
                got = _header(headers, name)
                if got != body:
                    raise Fault(HEADER_MISMATCH, f"Header mismatch: {name} " + (
                        "is missing" if got is None else f"{got[:60]!r} does not match the body's {str(body)[:60]!r}"),
                        status=400)
        return asked, True
    if headers is None:
        return state.version or LEGACY[0], False
    version = headers.get("MCP-Protocol-Version") or NO_HEADER
    if version in MODERN:
        raise Fault(INVALID_PARAMS, f"MCP-Protocol-Version {version} needs {META_VERSION} in the request's _meta.",
                    status=400)
    if version not in SUPPORTED:
        raise _unsupported(version)
    return version, False


def answer(msg, state, headers=None):
    """One JSON-RPC message -> (HTTP status, the response or None). `headers`: an HTTP request's, None on standard
    input."""
    if isinstance(msg, list):
        return 400, _error(None, Fault(INVALID_REQUEST, "One message at a time: Diane takes no JSON-RPC batch."))
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return 400, _error(None, Fault(INVALID_REQUEST, "Not a JSON-RPC 2.0 message."))
    method, rid = msg.get("method"), msg.get("id")
    request = "id" in msg
    if method is None and ("result" in msg or "error" in msg):
        return 202, None                        # a response: Diane sends no requests, so it answers none
    if not isinstance(method, str) or request and (rid is None or isinstance(rid, bool)
                                                   or not isinstance(rid, (str, int))):
        return 400, _error(rid if request else None, Fault(INVALID_REQUEST, "Not a JSON-RPC 2.0 request."))
    params = msg.get("params", {})
    if not request:
        return 202, None                        # notifications: initialized, cancelled (calls are quick)
    try:
        if not isinstance(params, dict):
            raise Fault(INVALID_PARAMS, "params is an object.", status=400)
        if method == "initialize":
            return 200, _result(rid, _initialize(params, state), None)
        version, modern = _version(method, params, state, headers)
        if method == "server/discover" and modern:
            result = {"supportedVersions": list(SUPPORTED), "capabilities": {"tools": {}},
                      "instructions": INSTRUCTIONS, "ttlMs": TTL_MS, "cacheScope": "public"}
        elif method == "ping" and not modern:
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
            if modern:
                result.update(ttlMs=TTL_MS, cacheScope="public")
        elif method == "tools/call":
            result = call_tool(params)
        else:
            raise Fault(NO_METHOD, f"Method not found: {method[:60]}", status=404 if modern else 200)
        return 200, _result(rid, result, version)
    except Fault as f:
        return f.status, _error(rid, f)


def _initialize(params, state):
    asked = params.get("protocolVersion")
    state.version = asked if asked in LEGACY else LEGACY[0]
    return {"protocolVersion": state.version, "capabilities": {"tools": {}}, "serverInfo": SERVER,
            "instructions": INSTRUCTIONS}


def _result(rid, result, version):
    if version in MODERN:
        result = {"resultType": "complete", **result, "_meta": {META_SERVER: SERVER}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, fault):
    error = {"code": fault.code, "message": fault.message}
    if fault.data is not None:
        error["data"] = fault.data
    return {"jsonrpc": "2.0", "id": rid, "error": error}


# ---------------------------------------------------------------------- standard input and output

def stdio_loop(infile, outfile, log=None):
    """Read messages from `infile` (bytes, one a line) until it ends; write each answer to `outfile`, in order."""
    state = State()
    for raw in infile:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            response = _error(None, Fault(PARSE_ERROR, "Parse error: a line that is not JSON."))
        else:
            t0 = time.monotonic()
            try:
                _, response = answer(msg, state)
            except Exception as e:              # a fault of Diane's: the caller is told, the log says what
                response = _error(msg.get("id") if isinstance(msg, dict) else None,
                                  Fault(INTERNAL, f"Internal error: {type(e).__name__}"))
                if log:
                    log(f"{type(e).__name__}: {e}")
            if log and isinstance(msg, dict) and msg.get("method") == "tools/call" and response is not None:
                name = (msg.get("params") or {}).get("name") if isinstance(msg.get("params"), dict) else None
                result = response.get("result") or {}
                what = response["error"]["code"] if "error" in response else "isError" if result.get("isError") else "ok"
                log(f"tools/call {str(name)[:40]}  {what}  {(time.monotonic() - t0) * 1000:.0f} ms")
        if response is not None:
            outfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            outfile.flush()


USAGE = """\
diane mcp

An AI app starts this, you do not: give the app the whole path of this `diane` command and the argument mcp in
its MCP settings, and it runs it as its own process whenever it needs it, e.g.

  claude mcp add diane -- /path/to/venv/bin/diane mcp
  {"mcpServers": {"diane": {"command": "/path/to/venv/bin/diane", "args": ["mcp"]}}}

What Diane recorded, as the read-only tools of an MCP server on standard input and output: diane_status,
diane_episodes, diane_episode (with its picture), diane_looks, diane_policy, diane_rules. Nothing but MCP messages
goes to standard output; log lines go to standard error; it ends when its standard input ends.
"""


def main(argv=None) -> int:
    for t in argv or []:
        if t in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        print(f"diane mcp: unknown option {t!r}\n\n{USAGE}", end="", file=sys.stderr)
        return 2
    if sys.stdin is None or sys.stdout is None:
        print("diane mcp: needs standard input and output (the AI app starts it with both as pipes)", file=sys.stderr)
        return 2
    try:
        stdin_fd, stdout_fd = sys.stdin.fileno(), sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        print("diane mcp: standard input or output is not a file it can read or write", file=sys.stderr)
        return 2
    if os.isatty(stdin_fd):
        print("diane mcp: an MCP server that an AI app starts as its own process; it now waits for MCP messages on "
              "standard input (diane mcp --help says how to give it to an app). Ctrl-C ends it.",
              file=sys.stderr, flush=True)
    # As Sara does: the messages are read from a private copy of standard input and written to a private copy of
    # standard output (binary: UTF-8 on every system, Windows' pipes too); descriptor 0 becomes the null device and
    # descriptor 1 standard error, so that nothing else (a print, a library, a child process) reads the client's
    # messages or writes among them.
    infile = os.fdopen(os.dup(stdin_fd), "rb")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, stdin_fd)
    os.close(nul)
    sys.stdin = open(os.devnull, "r")
    sys.stdout.flush()
    out = os.fdopen(os.dup(stdout_fd), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), stdout_fd)
    sys.stdout = sys.stderr

    def log(text):
        print(time.strftime("%Y-%m-%d %H:%M:%S ") + "diane mcp: " + text, file=sys.stderr, flush=True)
    from . import config
    log(f"the read-only tools of {config.DATA} on standard input and output")
    try:
        stdio_loop(infile, out, log)
    except KeyboardInterrupt:
        pass
    return 0

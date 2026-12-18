"""A stand-in for Claude Code in print mode with stream-json input and output (tests/test_session.py): one user
message per line in, the events of one turn out. "SLEEP n" in a message makes the turn last n seconds, "EXIT n"
ends the program with that code. Every message's text is appended to $FAKE_CLAUDE_HEARD when it is set."""
import json
import os
import sys
import time


def out(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    try:
        text = json.loads(line)["message"]["content"][0]["text"]
    except (ValueError, KeyError, IndexError):
        continue
    if os.environ.get("FAKE_CLAUDE_HEARD"):
        with open(os.environ["FAKE_CLAUDE_HEARD"], "a", encoding="utf-8") as f:
            f.write(text + "\n")
    out({"type": "system", "subtype": "init", "session_id": "fake-session", "model": "fake-model"})
    words = text.split()
    if "EXIT" in words:
        sys.exit(int(words[words.index("EXIT") + 1]))
    if text == "/compact":
        out({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"pre_tokens": 250000}})
        out({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 10, "result": ""})
        continue
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                        "input": {"command": "diane.py rules"}}],
                                          "usage": {"input_tokens": 3, "cache_read_input_tokens": 1000,
                                                    "cache_creation_input_tokens": 20}}})
    if "SLEEP" in words:
        time.sleep(float(words[words.index("SLEEP") + 1]))
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok: " + text[:40]}],
                                          "usage": {"input_tokens": 5, "cache_read_input_tokens": 1200,
                                                    "cache_creation_input_tokens": 30}}})
    out({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 1500, "result": "ok"})

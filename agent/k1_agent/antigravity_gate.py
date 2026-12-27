"""
Decides every tool call of an Antigravity session (a PreToolUse hook, started by agy; see antigravity.py). Allowed: the k1
tools, and opening the pictures that this same session got from them. Everything else is refused.

It runs on its own (`python -I antigravity_gate.py`), so it imports nothing from k1_agent. Antigravity ignores a hook that
fails, so any error here has to come out as a refusal.
"""
import json
import os
import sys

REFUSED = "Only the k1 tools can be used here, and read_file only for the pictures that they return."


def decide(event: dict) -> dict:
    call = event.get("toolCall") or {}
    name, args = call.get("name") or "", call.get("args") or {}
    if name.startswith("mcp_k1_"):
        return {"decision": "auto_approve"}
    if name == "read_file" and event.get("artifactDirectoryPath"):
        steps = os.path.realpath(os.path.join(event["artifactDirectoryPath"], ".system_generated", "steps"))
        path = os.path.realpath(str(args.get("Path") or "").removeprefix("file://"))
        inside = os.path.commonpath([steps, path]) == steps
        if inside and os.path.basename(path).startswith("media_") and path.lower().endswith((".jpg", ".jpeg", ".png")):
            return {"decision": "auto_approve"}
    return {"decision": "deny", "reason": REFUSED}


if __name__ == "__main__":
    try:
        answer = decide(json.load(sys.stdin))
    except Exception:
        answer = {"decision": "deny", "reason": REFUSED}
    print(json.dumps(answer))

"""The Dice plugin for JARVIS: an MCP server on stdin and stdout, using only Python's standard library.

JARVIS starts this file when the plugin is on and asks it for its tools. To add one, write a function and put it in
TOOLS with a description and its arguments. Whatever the function returns is what JARVIS is told.
"""
import json
import random
import re
import sys


def roll(dice="1d6"):
    found = re.fullmatch(r"\s*(\d*)\s*d\s*(\d+)\s*", str(dice).lower()) or re.fullmatch(r"\s*(\d+)\s*", str(dice))
    if not found:
        raise ValueError("say the dice like 2d6, or a number of sides")
    count, sides = (int(found.group(1) or 1), int(found.group(2))) if found.lastindex == 2 else (1, int(found.group(1)))
    if not 1 <= count <= 20 or not 2 <= sides <= 1000:
        raise ValueError("up to 20 dice, each with 2 to 1000 sides")
    rolls = [random.randint(1, sides) for _ in range(count)]
    return f"{', '.join(map(str, rolls))}" + (f" (total {sum(rolls)})" if count > 1 else "")


def flip():
    return random.choice(["Heads", "Tails"])


TOOLS = {
    "roll": {
        "run": roll,
        "description": "Roll dice, like 2d6 (two six-sided dice) or d20.",
        "arguments": {"dice": {"type": "string", "description": "Like 1d6, 2d6 or d20"}},
    },
    "flip": {
        "run": flip,
        "description": "Flip a coin.",
        "arguments": {},
    },
}


def answer(message):
    method, ident = message.get("method"), message.get("id")
    if method == "initialize":
        result = {"protocolVersion": (message.get("params") or {}).get("protocolVersion", "2025-03-26"),
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "dice", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": name, "description": tool["description"],
                               "inputSchema": {"type": "object", "properties": tool["arguments"]}}
                              for name, tool in TOOLS.items()]}
    elif method == "tools/call":
        params = message.get("params") or {}
        tool = TOOLS.get(params.get("name"))
        if tool is None:
            result = {"content": [{"type": "text", "text": "There's no tool called that."}], "isError": True}
        else:
            try:
                text = str(tool["run"](**(params.get("arguments") or {})))
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            except Exception as exc:
                result = {"content": [{"type": "text", "text": f"It didn't work: {exc}"}], "isError": True}
    elif ident is None:
        return None                      # a notification: nothing to answer
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = answer(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
